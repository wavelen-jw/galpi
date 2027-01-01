"""Prepare a turn's tool descriptions once. Live permissions stay with Run and Access."""
from dataclasses import dataclass
import json
import re

from . import collection_plan, personal as memory, recurrence, search_web
from .backend.runtime import schema
from .core import tools
from .writing.lookup import Lookup
from .writing.profiles import ATTACHMENT


# A selected aggregate already has an immutable source. External research
# remains available when the user explicitly asks for it alongside the data.
_WEB_REQUEST = re.compile(
    r"웹|인터넷|온라인|외부\s*(?:자료|출처|검색|조사)|뉴스|검색해|찾아봐|\b(?:web|internet|online|search)\b", re.I)


UNREAD = (" For whole-file review, read(source='unread',start=1,count=30) batches remaining "
          "blocks of current attachments across files. Follow next_read for gaps. "
          "Disclose incomplete coverage.")
SEARCH_DESCRIPTION = ("Find relevant originals across files, past chats and local collections "
                      "by keyword and meaning, even when the user gives no filename. "
                      "Results are original passages grouped by source, not decisions. ")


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
        "search", SEARCH_DESCRIPTION + " ".join(f"{k}: {desc}." for k, desc in collections.items()),
        {"query": text})
    scoped = schema(
        "search_in", "Narrow a search to one collection. Use outline for file sections "
        "and editions. Empty query lists conversations or a source's outline.",
        {"query": text, "collection": {"type": "string", "enum": kinds},
         "source": {"type": ["string", "null"], "description":
                    "Exact file, section or turn ID. Use JSON null for the whole collection."}})
    reader = tools.available(False, False)[1]
    if "documents" in kinds:
        scoped["parameters"]["properties"]["source"]["description"] = (
            "Copy the file source (D...), file header ref, section source or turn ID. "
            "Never use a passage ref. JSON null only for the whole collection.")
        reader["description"] += (" For file blocks use source D... or a file header ref, count 1..30. "
                                  "Copy next_read to continue.")
    reader["description"] += " A passage ref (S number) reads only that passage at start=1,count=1."
    links = schema(
        "related", "Use an exact source ID to look up adjacent turns by role and branch, "
        "attached files, same-name editions, or a confirmed record's origin. "
        "Links alone imply neither acceptance nor precedence.", {"source": text})
    return [search, scoped, reader, links] + options


def restricted_menu(*, readable, unread, writing):
    """A constrained source request has no discovery tools, even in automatic mode."""
    result = []
    if readable:
        reader = tools.available(False, False)[1]
        reader["description"] = "Read only the supplied attachment IDs or passage references."
        if unread:
            reader["description"] += UNREAD
        result.append(reader)
    if writing:
        result.append(writing)
    return result


def assemble_menu(*, web, personal, collections, account_memory, writing, working,
                  attachment, choices, gateway, native_web):
    """Build the ordered list from resolved options without reading any settings or data."""
    if gateway and web:
        return [search_web.TOOL]
    available = menu(web, personal, collections)
    if account_memory:
        available = [memory.ACCOUNT_MEMORY if t is memory.MEMORY else t for t in available]
    if writing:
        available.append(writing)
    if working:
        reader = next((t for t in available if t["name"] == "read"), None)
        if reader is None:
            reader = tools.available(False, False)[1]
            available.append(reader)
        reader["description"] += " For this working copy use source 'working', start = F number."
    if attachment is not None:
        for tool in available:
            if tool.get("name") == "read":
                tool["description"] += UNREAD + " " + attachment
    if choices is not None:
        available.append(collection_plan.offer(choices))
    if gateway:
        available.append(search_web.TOOL)
    elif native_web:
        available.append({"type": "web_search"})
    return available


@dataclass(frozen=True)
class TurnTools:
    tools: list[dict]
    writing: Lookup | None = None
    choices: collection_plan.Choices | None = None
    light: bool = False
    custom_sources: bool = False
    local_only: bool = False
    conversations_only: bool = False
    native_web: bool = False


def _restricted(store, owner, params, evidence, model, config, limit):
    if limit.mode == "conversation" and hasattr(store, "files"):
        evidence.readable_files = tuple(sorted(store.files))
    evidence.attachments_only = limit.mode == "current"
    evidence.conversation_only = not evidence.attachments_only
    evidence.personal = evidence.history = False
    writing = option = None
    if getattr(params, "writing_mode", None) == "auto":
        writing = Lookup.for_model(model)
        writing.config = config
        option = writing.offer(store, {"question": params.text, "parent": None}, None, preference_owner=owner)
    limited = restricted_menu(readable=bool(evidence.readable_files),
                              unread=bool(evidence.current_files) or limit.mode == "files",
                              writing=option)
    return TurnTools(limited, writing=writing)


def prepare_tools(*, store, owner, row, params, evidence, model, config, limit, web, personal, collections):
    """Resolve the admitted view and account preferences before assembling tool metadata."""
    evidence.current_files = tuple(json.loads(row["attachments"]))
    evidence.readable_files = getattr(store, "branch_files", ()) or evidence.current_files
    if limit:
        return _restricted(store, owner, params, evidence, model, config, limit)

    doc = getattr(params, "onedit", None)
    mode = getattr(params, "writing_mode", None)
    automatic = getattr(store, "auto_tools", False)
    light = bool(not web and model and model.compact_first and automatic
                 and (mode in ("auto", "off") or (doc and doc.get("mode") == "compose")))
    custom = False
    if light and collections is not None:
        collections = evidence.on_demand_collections(collections)
        custom = any(s.name in collections for s in evidence.skills)
    tracking = personal and getattr(store, "auto_memory", True)
    if tracking and light and getattr(store, "common", False):
        tracking = (recurrence.offer_change(row["question"]) or
                    (not getattr(getattr(store, "references", None), "no_past", False) and
                     recurrence.stated(row["question"])))
    writing = option = None
    if (not web and mode == "auto" and not params.correction
            and (not doc or doc == {"mode": "compose"} or doc.get("mode") == "file")):
        writing = Lookup.for_model(model)
        target = params.target or (doc or {}).get("_writing_turn")
        writing.config = config
        # Visiting providers get only the branch grant. Preferences still belong to the member.
        library_owner = None if getattr(store, "thread_only", False) else owner
        option = writing.offer(store, row, target, owner=library_owner, preference_owner=owner)

    choices = None
    if not web and getattr(store, "collection_enabled", False) and not getattr(store, "connector_records", None):
        retry = params.retry_of
        choices = collection_plan.Choices(store, retry or row["parent"], exact=bool(retry))

    local_stats = (not web and any("statistics" in r for r in getattr(store, "connector_records", ()))
                   and not _WEB_REQUEST.search(params.text))
    allow_web = (not getattr(store, "private_transcript", False) and not local_stats
                 and (web or (automatic and model is not None)))
    gateway = bool(allow_web and search_web.configured())
    native = bool(allow_web and not gateway and not web and model and model.public_web)
    tools_for_turn = assemble_menu(
        web=web, personal=tracking, collections=collections,
        account_memory=getattr(store, "common", False) and tracking and not web,
        writing=option, working=not web and (doc or {}).get("mode") == "working",
        attachment=config.get("attachment", ATTACHMENT) if not web and evidence.current_files else None,
        choices=choices, gateway=gateway, native_web=native)
    if not web and not getattr(store, "connector_records", None) and (offers := getattr(store, "works_offers", ())):
        from datetime import datetime
        from .works_features import LABELS, KST
        tools_for_turn.append(schema("prepare_works",
            f"한국 기준 오늘 {datetime.now(KST).date()}. 네이버웍스 실제 업무 요청을 본인 확인 화면으로 넘긴다. "
            "조회나 실행은 되지 않으므로 결과를 지어내지 말 것. 미제출 재안내는 제공될 때만 remind를 사용. "
            "target은 명시된 받는 주소나 검색어, day는 YYYY-MM-DD, start/end는 YYYY-MM-DDTHH:MM. "
            "제목 title, 내용 body. 미상은 빈 문자열. " + ", ".join(k+"="+LABELS[k] for k in offers),
            {"feature":{"type":"string","enum":offers},
             **{k:{"type":"string"} for k in ("title","body","day","start","end","target")}}))
    if not web and (lookup := getattr(store, "public_lookup", None)):
        tools_for_turn.extend(lookup.tools)
    return TurnTools(tools_for_turn, writing=writing, choices=choices, light=light, custom_sources=custom,
                     local_only=bool(collections) and set(collections) <= {"memory", "conversations"},
                     conversations_only=bool(collections) and set(collections) == {"conversations"},
                     native_web=native)
