"""Read-only source tools. Memory suggestions remain pending until user approval."""

import asyncio
import json
import re
import threading
import time
from contextlib import nullcontext
from copy import copy, deepcopy

from galpi.backend.embeddings import EmbeddingError
from galpi.backend.materials import passage_row
from galpi.backend.runtime import (Evidence, SEARCH, READ, SUGGEST, DENSE_SEARCH_SECONDS,
                              LEXICAL_SEARCH_SECONDS, schema, solar_nullable_search_source, limits)
from galpi.backend.store import dump, now, uid


def available(web, personal, collections=None):
    if web:
        return [{"type": "web_search"}, schema(
            "public_docs", "Search public OpenAI developer documentation.",
            {"query": {"type": "string"}})]
    reader = READ | {"description": READ["description"] +
                     " For an omitted interval use TURN@question:0-900 or TURN@answer:0-900 "
                     "(zero-based Unicode positions, end exclusive, max 900)."}
    search = deepcopy(SEARCH)
    if collections:
        kinds = list(collections)
        if "documents" in kinds:
            kinds.append("outline")
        search["parameters"]["properties"]["collection"]["enum"] = kinds
        search["parameters"]["properties"]["source"]["description"] = (
            "Exact source ID in that collection or JSON null. Use read for a known turn or record.")
        descriptions = {
            "conversations": "conversations: earlier user messages and assistant drafts, including omitted text. Empty query lists turns.",
            "documents": "documents: approved files, respecting source and edition.",
            "outline": "outline: file sections and editions. Empty query lists sections with source.",
            "memory": "memory: user-confirmed records in scope.",
        }
        search["description"] = "Find originals. " + " ".join(descriptions[k] for k in kinds)
    if collections == ():
        return [SUGGEST] if personal else []
    return [search, reader] + ([SUGGEST] if personal else [])


class Access:
    def __init__(self, evidence, row, params, provider, guard, until):
        self.evidence = evidence
        self.row, self.params, self.provider = row, params, provider
        self.guard, self.until = guard, until
        self.dense = True

    async def _read(self, name, args, dense, seconds):
        # A worker which finishes after the timeout must not publish citation handles.
        if seconds <= 0:
            raise TimeoutError
        stopped = threading.Event()
        work = copy(self.evidence)
        work.refs = work.refs.copy()

        def check():
            if stopped.is_set():
                raise TimeoutError

        try:
            async with asyncio.timeout(seconds):
                value = await asyncio.to_thread(work.tool, name, args, dense=dense, check=check)
            with work.store.db() as db:
                self.guard(db)
            if limits(value) > 125000:
                return {"error": "range_too_large", "hint": "Use a smaller source interval."}
            self.evidence.refs = work.refs
            return value
        finally:
            stopped.set()

    def _stage(self, args):
        quote, scope = args["quote"], args["scope"]
        if not (0 < len(quote) <= 4000 and quote in self.row["question"] and 0 < len(scope) <= 200):
            raise ValueError("invalid_candidate")
        with self.evidence.store.db() as db:
            db.execute("begin immediate")
            self.guard(db)
            fields = self.evidence.owner, self.row["id"], quote
            if not db.execute("select 1 from memories where owner=? and source=? and body=?", fields).fetchone():
                db.execute("insert into memories(id,owner,body,scope,source,confirmed,active,updated)"
                           " values(?,?,?,?,?,0,0,?)",
                           (uid("M"), fields[0], quote, scope, fields[1], now()))
        return {"status": "pending_user_confirmation"}

    async def _use(self, name, args):
        ev = self.evidence
        with ev.store.db() as db:
            self.guard(db)
        left = self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError
        if self.params.web:
            if name != "public_docs":
                raise PermissionError
            from galpi.backend.mcp import docs
            async with asyncio.timeout(left):
                return await docs(args["query"])
        if name == "suggest_memory" and ev.personal:
            return self._stage(args)
        if name == "search":
            args = solar_nullable_search_source(self.provider, ev.store, ev.owner, self.row, self.params.target, args)
            if args is None:
                return {"error": "invalid_search_source_scope", "hint": "Use exact source ID or JSON null."}
            if args["collection"] == "memory" and args["source"] is not None:
                return {"error": "invalid_search_source_scope",
                        "hint": "For a record ID use read. For a general memory lookup use JSON null, not a string."}
            if args["collection"] in {"documents", "memory", "conversations"} and args["query"].strip():
                if self.dense:
                    try:
                        return await self._read(name, args, True, min(DENSE_SEARCH_SECONDS, left-LEXICAL_SEARCH_SECONDS))
                    except TimeoutError:
                        self.dense = False
                hits = await self._read(name, args, False, min(LEXICAL_SEARCH_SECONDS, self.until-time.monotonic()))
                return {"search_mode": "lexical_only_after_timeout", "results": hits}
        elif name != "read":
            raise PermissionError
        return await self._read(name, args, False, left)

    async def run(self, call, index):
        start = time.monotonic()
        name = call["name"]
        try:
            if index >= 8:
                value = {"error": "tool_budget"}
            else:
                value = await self._use(name, json.loads(call["arguments"]))
            if limits(value) > 125000:
                value = {"error": "range_too_large"}
        except TimeoutError:
            value = {"error": "time_budget"}
        except EmbeddingError:
            value = {"error": "embedding_error"}
        except (KeyError, AttributeError, TypeError, ValueError, PermissionError):
            value = {"error": "unavailable_or_invalid_request"}
        outcome = (value.get("error") or value.get("search_mode")) if isinstance(value, dict) else None
        item = dict(type="function_call_output", call_id=call["call_id"], output=dump(value))
        return item, dict(operation="client_tool", name=name, outcome=outcome or "returned",
                          seconds=round(time.monotonic()-start, 3))


class Sources(Evidence):
    policy_id: str
    """Use the same answer visibility policy for lookup as for direct replay."""

    def cite(self, source, location, title):
        # Search names an interval by its heading, read uses a generic title.
        # Keep the original number and title for this exact immutable interval.
        from galpi.backend.history import PART
        if source.startswith("T") and PART.fullmatch(location):
            for i, ref in enumerate(self.refs, 1):
                if ref["source"] == source and ref["location"] == location:
                    return f"S{i}"
        return super().cite(source, location, title)

    def collections(self, db, *, outside=()):
        """Never advertise empty archives as alternate editions of an accessible text."""
        kinds = []
        if (self.head or self.history) and self.history_records(db, exists=True, outside=outside).fetchone() is not None:
            kinds.append("conversations")
        if db.execute("select 1 from sources where owner=? and approved=1 limit 1",
                      (self.owner,)).fetchone():
            kinds.append("documents")
        if self.personal and self.memory_rows(db):
            kinds.append("memory")
        return tuple(kinds)

    def _cited_source(self, number, check):
        # S numbers belong to this branch's reference list, not to any global index.
        # Resolve only the single record or block. No search or title fallback.
        if number > len(self.refs):
            raise ValueError("unknown_reference")
        ref = self.refs[number-1]
        with self.store.db() as db:
            if check:
                check()
            if ref["source"].startswith("T"):
                # Re-resolve in this request's scope. A citation can address
                # just one side of a turn or an exact Unicode interval.
                if not (self.head or self.history) or not db.execute(
                    "select 1 from users where id=? and epoch=?", (self.owner, self.epoch)
                ).fetchone():
                    raise PermissionError("unavailable_reference")
                row = self.history_records(db, ref["source"]).fetchone()
                if not row:
                    raise PermissionError("unavailable_reference")
                loc = ref["location"]
                meta = dict(ref=f"S{number}", source=row["id"], created=row["created"])
                if loc == "record" and row["answer"]:
                    return dict(row) | meta
                if loc in ("question", "answer") and row[loc]:
                    return dict(meta, role=loc, body=row[loc])
                from galpi.backend.history import extract_range
                return meta | extract_range(row, loc)
            if ref["location"] == "record" and ref["source"].startswith("M"):
                if not self.personal or not db.execute(
                    "select 1 from users where id=? and epoch=? and personalize=1",
                    (self.owner, self.epoch),
                ).fetchone():
                    raise PermissionError("unavailable_reference")
                for record in self.memory_rows(db):
                    if record["id"] == ref["source"]:
                        keys = ("body", "scope", "source", "updated", "kind")
                        return {key: record[key] for key in keys} | {"ref": f"S{number}"}
                raise PermissionError("unavailable_reference")
            rows = db.execute(
                """select b.n,b.loc,b.body,b.structure from blocks b
                   join sources s on s.id=b.source join users u on u.id=s.owner
                   where s.owner=? and u.epoch=? and s.approved=1
                   and s.id=? and b.loc=? limit 2""",
                (self.owner, self.epoch, ref["source"], ref["location"])).fetchall()
            if len(rows) != 1:
                raise PermissionError("unavailable_reference")
            block = passage_row(rows[0], model_view=self.structured_documents)
            return [dict(block, ref=f"S{number}", source=ref["source"], title=ref["title"])]

    def _file_id(self, source, check):
        """Resolve an exact file header on this branch. Never promote a passage."""
        if not re.fullmatch(r"S[1-9][0-9]{0,6}", source):
            return source
        n = int(source[1:])
        ref = self.refs[n-1] if n <= len(self.refs) else None
        if not ref or ref["location"] != "file" or not ref["source"].startswith("D"):
            raise PermissionError("unavailable_reference")
        with self.store.db() as db:
            if check:
                check()
            if not db.execute(
                    """select 1 from sources s join users u on u.id=s.owner
                       where s.id=? and s.name=? and s.owner=? and s.approved=1 and u.epoch=?
                       and not exists(select 1 from blocks where source=s.id and loc='file')""",
                    (ref["source"], ref["title"], self.owner, self.epoch)).fetchone():
                raise PermissionError("unavailable_reference")
        return ref["source"]

    def tool(self, name, args, *, dense=True, check=None):
        if name == "read":
            source = args["source"]
            if (not isinstance(source, str) or not source.partition("@")[0].strip()
                    or source.strip().casefold() == "null"):
                raise ValueError("missing_read_source")
            if re.fullmatch(r"S[1-9][0-9]{0,6}", source):
                if (type(args["start"]) is not int or args["start"] != 1
                        or type(args["count"]) is not int or not 1 <= args["count"] <= 30):
                    raise ValueError("invalid_reference_range")
                return self._cited_source(int(source[1:]), check)
        if name == "search":
            kind, source = args["collection"], args["source"]
            if source is not None and (not isinstance(source, str) or not source.strip()
                                       or source.strip().casefold() == "null"):
                raise ValueError("invalid_scope")
            # Resolve a file-level handle from this branch only. A block
            # citation must never be promoted to a document-wide search.
            if kind in {"documents", "outline"} and source:
                args = dict(args, source=self._file_id(source, check))
            if kind == "memory" and (not self.personal or source is not None):
                raise PermissionError("use_read_for_memory_id")
        index = getattr(self.store, "history_index", None)
        if index and index.recover and dense and name == "search" and index.cold_encoder:
            dense = False
        if (index and index.recover and dense and name == "search"
                and args.get("collection") == "documents"):
            from galpi.backend.embeddings import contract
            sid = (args.get("source") or "").partition("@")[0]
            c = contract()
            with self.store.db() as db:
                ready = c.dim and db.execute("""SELECT 1 FROM sources s JOIN blocks b ON b.source=s.id
                    WHERE s.owner=? AND s.approved=1 AND (?='' OR s.id=?)
                    AND b.vec_contract=? AND length(b.vec)=? LIMIT 1""",
                    (self.owner,sid,sid,c.key,8*c.dim)).fetchone()
            # No usable vectors yet: do not wait for a batch or a cold loader.
            dense = bool(ready)
        priority = index and dense and name == "search" and args.get("query")
        with index.foreground(check) if index is not None and priority else nullcontext():
            value = super().tool(name, args, dense=dense, check=check)
        if (index and index.recover and name == "search" and args.get("collection") == "documents"
                and isinstance(value,dict) and value.get("index",{}).get("dimension")
                and value["index"].get("pending_blocks")):
            for sid in dict.fromkeys(hit["source"] for hit in value["passages"]):
                index.submit_file(self.owner,sid,current=True)
        if name == "search" and args.get("collection") == "memory":
            # A search hit previously dropped kind, scope and time. Preserve each
            # approved record separately; the latest hit is not necessarily current.
            with self.store.db() as db:
                allowed = {r["id"]: r for r in self.memory_rows(db)}
                for hit in value:
                    item = allowed.get(hit["source"])
                    if item is None:
                        raise PermissionError("memory_unavailable")
                    hit.update(kind=item["kind"], scope=item["scope"], updated=item["updated"],
                               user_confirmed=True, chars=len(item["body"]))
                    if len(hit["excerpt"]) < len(item["body"]):
                        hit["read_full"] = item["id"]
            return value
        if (name != "search" or args.get("collection") != "conversations"
                or not isinstance(value, list)):
            return value
        # A conversation hit identifies a specific interval, not just the
        # first 800 characters. Resolve the tail with the same grant and ID.
        from galpi.backend.history import PART, extract_range

        with self.store.db() as db:
            paired = set()
            for hit in value:
                source, _, loc = hit["range_source"].partition("@")
                match = PART.fullmatch(loc)
                if not match or source != hit["source"]:
                    raise ValueError("invalid_hit")
                side = match[1]
                hit["role"] = "user" if side == "question" else "assistant"
                if check:
                    check()
                row = self.history_records(db, source).fetchone()
                if row is None:
                    raise PermissionError("source_unavailable")
                body = extract_range(row, loc)["body"]
                if not body.startswith(hit["excerpt"]):
                    raise ValueError("source_mismatch")
                hit["excerpt"] = body
                if side == "answer" and source not in paired:
                    question = row["question"]
                    hit["paired_question"] = dict(
                        excerpt=question[:240], chars=len(question), role="user",
                        ref=self.cite(source, "question", "사용자 발언"))
                    paired.add(source)
        return value

    def history_records(self, db, source=None, *, outline=False, containing=None, user_before=None,
                        recall_before=None, with_answers=True, exists=False, visible_ids=None, proof=False, outside=()):
        # Match the visible-answer policies of this turn, including older
        # text-only personal chats. No execution items are read here.
        policies = (self.policy_id, *getattr(self.store, "visible_policies", ()))
        scope = getattr(self.store, "references", None)
        if exists or visible_ids is not None:
            sql = "SELECT id FROM turns WHERE "
            args = []
        elif user_before:
            # A writing preference must be supported by the user's own original.
            # Do not load answer text or count a later/concurrent request.
            sql = """SELECT id,question FROM turns WHERE epoch=? AND workspace=? AND length(question)<=4000
                     AND rowid < (SELECT rowid FROM turns WHERE owner=? AND id=?)
                     AND json_extract(receipts,'$[#-1].learningOff') IS NOT 1 AND """
            args = [self.epoch, self.workspace, self.owner, user_before]
        elif recall_before:
            # Use the same grants for matching and reopening. Only the visible
            # text, never provider items, later turns or an older answer epoch.
            answer = "answer" if with_answers else "NULL AS answer"
            sql = f"""SELECT id,parent,created,rowid AS seq,question,attachments,{answer},
                       CASE WHEN instr(receipts,'"contextReferences"')>0
                       THEN json_extract(receipts,'$[#-1].contextReferences') END AS used,refs
                     FROM turns WHERE epoch=? AND rowid < (
                       SELECT rowid FROM turns WHERE owner=? AND id=?) AND """
            args = [self.epoch, self.owner, recall_before]
        else:
            # Both sides of this branch remain available. Tool reads of
            # other chats cannot expand a decision into an entire AI draft.
            answer, args = "answer", []
            if scope and not scope.drafts and not proof and (scope.history or scope.linked):
                answer = "CASE WHEN id IN (SELECT value FROM json_each(?)) THEN answer END"
                args.append(dump([r["id"] for r in self.store.rows if r["access"] in ("raw", "shared")]))
            if outline:
                sql = f"""SELECT id,parent,created,substr(question,1,360) AS question,attachments,
                                substr({answer},1,240) AS preview FROM turns WHERE epoch=? AND """
                args.append(self.epoch)
            else:
                sql = f"""select id, question, case when epoch=? and
                         substr(provider,instr(provider,'/history=')+9) in (select value from json_each(?))
                         then {answer} end as answer, created from turns where """
                args = [self.epoch, dump(policies), *args]
        sql += """owner=? and status='completed'
                  and not exists (select 1 from settings where name='studio.turn.'||turns.id)
                  and workspace in (select value from json_each(?))
                  and id not in (select turn from withheld where owner=?)"""
        spaces = getattr(self.store, "search_spaces", (self.workspace,))
        args.extend((self.owner, dump(spaces), self.owner))
        if getattr(self.store, "common", False):
            # A thread-scoped disclosure remains usable in its own branch.
            # The same filter covers proactive recall, tool searches and reads.
            branch = [r["id"] for r in self.store.rows if r["access"] in ("raw", "shared")]
            if getattr(scope, "no_past", False):
                sql += " AND id IN (SELECT value FROM json_each(?))"
            else:
                sql += """ AND (instr(receipts, '"chatLocal":true')=0 OR id IN (SELECT value FROM json_each(?)))"""
            args.append(dump(branch))
            # Exact installed keys, including the provider-account fingerprint.
            sql += """ AND substr(provider,1,instr(provider,'/history=')-1) IN (SELECT value FROM json_each(?))
                       AND substr(provider,instr(provider,'/history=')+9) IN (SELECT value FROM json_each(?))"""
            args.extend((dump(list(self.store.destinations)), dump(policies)))
            if self.store.blocked:
                sql += " AND id NOT IN (SELECT value FROM json_each(?))"
                args.append(dump(list(self.store.blocked)))
        else:
            sql += " and (substr(provider,1,length(?))=?"
            args.extend((self.destination, self.destination))
            extra = getattr(self.store, "shared", ())
            if extra:
                sql += " or id in (select value from json_each(?))"
                args.append(dump(extra))
            sql += ")"
        # Internal validation of stored preferences must still see their
        # evidence across chats. Only user-authored requests support recurrence.
        local = scope and not scope.history and not user_before and visible_ids is None
        if scope is not None and local and scope.linked and self.history:
            allowed = [r["id"] for r in self.store.rows if r["access"] in ("raw", "shared")]
            allowed.extend(s for s in scope.linked if s.startswith("T"))
            allowed.extend(getattr(self, "linked_origins", ()))
            sql += " and id in (select value from json_each(?))"
            args.append(dump(allowed))
        elif not self.history or getattr(self.store, "thread_only", False) or local:
            sql += """ and id in (with recursive lineage(id,parent) as (
                select id,parent from turns where owner=? and id=?
                union all select t.id,t.parent from turns t join lineage l on t.id=l.parent where t.owner=?
            ) select id from lineage)"""
            args.extend((self.owner, self.head, self.owner))
        if exists:
            if outside:
                sql += " AND id NOT IN (SELECT value FROM json_each(?))"
                args.append(dump(outside))
            # Fixed access predicates; variable IDs and filters are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            return db.execute(sql + " LIMIT 1", args)
        if visible_ids is not None:
            # Fixed access predicates; variable IDs and filters are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            return db.execute(sql + " AND id IN (SELECT value FROM json_each(?))", [*args, dump(visible_ids)])
        if containing:
            sql += " AND epoch=? AND instr(question,?)>0"
            args.extend((self.epoch, containing))
        if source:
            # Fixed access predicates; variable IDs and filters are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            return db.execute(sql + " and id=?", [*args, source])
        if user_before:
            # The (owner,epoch) index is already ordered by rowid. Avoid
            # sorting the entire account's receipts in the commit transaction.
            # Fixed access predicates; variable IDs and filters are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            return db.execute(sql + " ORDER BY rowid DESC LIMIT 80", args)
        # Fixed access predicates; variable IDs and filters are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        return db.execute(sql + " order by created desc,rowid desc", args)
