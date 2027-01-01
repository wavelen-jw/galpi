"""One foreground generation with optional same-provider tool exchanges."""

import asyncio
import json
from collections.abc import Callable
import time
from contextlib import ExitStack, aclosing, asynccontextmanager

from openai import APITimeoutError

from galpi.backend.chat_timing import active_timing, failure_reason
from galpi.backend.compaction import policy
from galpi.backend.postgres import StorageUnavailable
from galpi.backend.runtime import TURN_SECONDS, ANSWER_RESERVE_SECONDS, GUIDE, ProviderFailure, limits
from galpi.backend.store import digest, dump

from .context import assemble, fit, flatten
from .tools import Access, available, Sources


def interrupted_usage(value):
    """Only numerical counters from an interrupted call may enter its receipt."""
    if not isinstance(value, dict):
        return {}
    def counters(group, names):
        return {k:group[k] for k in names if type(group.get(k)) is int and 0 <= group[k] < 2**50}
    usage = counters(value, ("input_tokens","output_tokens","total_tokens"))
    for key, names in (("input_tokens_details", ("cached_tokens","cache_write_tokens")),
                       ("output_tokens_details", ("reasoning_tokens",))):
        details = value.get(key)
        if isinstance(details,dict) and (numbers:=counters(details,names)):
            usage[key]=numbers
    return usage


class Run:
    refill = None
    tool_reserve = 0
    tool_round = 0
    setup_rounds = 0
    fit = staticmethod(fit)

    def __init__(self, store, owner, turn, params, provider, emit, *,
                 sources: Callable[..., Sources]=Sources, menu=available, access=Access):
        self.started = time.monotonic()
        self.tool_seconds = 0.0
        self.deadline = self.started + TURN_SECONDS
        self.timer: asyncio.Timeout | None = None
        self.store, self.owner, self.turn = store, owner, turn
        self.params, self.provider, self.emit = params, provider, emit
        with store.db() as db:
            self.row = dict(db.execute("select * from turns where id=? and owner=?",
                                       (turn, owner)).fetchone())
            personal, epoch = db.execute("select personalize,epoch from users where id=?", (owner,)).fetchone()
            thread_only = getattr(store, "thread_only", False)
            if thread_only:
                personal = False
            self.evidence = sources(store, owner, self.row["epoch"], params.history and not thread_only, personal,
                                    provider.key.rsplit("/", 1)[0], self.row["parent"], self.row["workspace"])
            self.evidence.policy_id = self.row["provider"].partition("/history=")[2]
            # A revocation between admission and execution must still reach finish().
            # execute() rechecks policy before building or sending the view.
            collections = (None if params.web or epoch != self.row["epoch"] or self.current_input_only()
                           else self.evidence.collections(db))
        self.tools = menu(params.web, personal, collections)
        self.access = access(self.evidence, self.row, params, provider, self.guard,
                             self.deadline - ANSWER_RESERVE_SECONDS)
        self.receipts: list[dict] = []
        self.usage_attempt = None
        self.answer, self.status, self.error = "", "failed", None
        self.remaining = 500000
        self._tool_settings()

    def _tool_settings(self):
        guide = getattr(self.provider, "instructions", GUIDE)
        self.overhead = 2048 + limits(self.tools) + limits(guide)

    def drop_optional_tools(self) -> bool:
        """Withdraw an optional menu before admitting an otherwise valid input."""
        return False

    def current_input_only(self):
        return False

    def guard(self, db):
        r = db.execute("select epoch from users where id=?", (self.owner,)).fetchone()
        if not r or r[0] != self.row["epoch"]:
            raise PermissionError("permissions_changed")

    @asynccontextmanager
    async def answer_db(self):
        # Keep a streamed answer in memory during a short promotion. Retry only
        # checkout, never a command, commit, tool or provider call.
        with ExitStack() as stack:
            while True:
                try:
                    db = stack.enter_context(self.store.db())
                    break
                except StorageUnavailable as exc:
                    now = time.monotonic()
                    if self.reconnect_until is None:
                        self.reconnect_until = now + 15
                    if str(exc) != "postgres_unavailable" or now >= self.reconnect_until:
                        raise
                    await asyncio.sleep(.5)
            yield db

    reconnect_until: float | None = None

    async def save(self, kind, items):
        async with self.answer_db() as db:
            db.execute("begin immediate")
            self.guard(db)
            self.store.add_items(db, self.turn, kind, items)
            if kind in ("input","tool") and getattr(self.store,"common",False):
                from ..file_access import record_inputs
                record_inputs(db, self)

    def view(self):
        with self.store.db() as db:
            self.guard(db)
            return assemble(db, self.row, self.params, self.provider, self.evidence)

    def request_tools(self, items, *, final=False):
        return self.tools

    def tool_round_limit(self):
        return 4

    def setup_only(self, calls):
        """A successful disclosure with no actual task tool run."""
        return False

    def release_tool_space(self, call, value, available):
        """Return bytes freed by a tool result that fits and shrinks subsequent menus."""
        return 0

    async def measure(self, items, caps, bound):
        native = any(p.get("type") in {"input_file", "input_image"} for i in items
                     if isinstance(i.get("content"), list) for p in i["content"])
        estimate = limits(items) + self.overhead
        if caps.exact_count and (native or estimate > bound):
            with self.store.db() as db:
                self.guard(db)
            count = await self.provider.count_input(items, self.request_tools(items))
            if type(count) is not int or count < 0:
                raise ValueError("invalid_input_count")
            self.receipts.append(dict(operation="count", input_tokens=count))
            return count
        if native:
            raise ValueError("media_input_count_unavailable")
        return estimate

    async def account_attempt(self, usage=None):
        if self.usage_attempt:
            attempts, token = self.usage_attempt
            self.usage_attempt = None
            await asyncio.to_thread(attempts.complete, token, usage)

    async def consume_stream(self, events, replace_partial):
        """Keep replacement text private until the complete response passes the run guard."""
        result = first = None
        self.last_delta_at = None
        self.response_at = None
        replacement = []
        async with aclosing(events) as stream:
            async for event, value in stream:
                if event == "response":
                    if not isinstance(value, dict):
                        raise RuntimeError("invalid_response")
                    self.response_at = time.monotonic()
                    result = value
                    self.received_usage = value.get("usage")
                    if getattr(self, "usage_attempt", None):
                        # Preserve usage before stream cleanup. Keep local
                        # fsync and DB wait out of provider/teardown metrics.
                        try:
                            await self.account_attempt(value.get("usage"))
                        finally:
                            self.usage_wait = time.monotonic() - self.response_at
                    # Reject trailing events, but bound the wait for transport EOF
                    # once the final response and usage are already committed.
                    eof = object()
                    deadline = asyncio.timeout(0.1)
                    try:
                        async with deadline:
                            if await anext(stream, eof) is not eof:
                                raise RuntimeError("events_after_end")
                    except TimeoutError:
                        if not deadline.expired():
                            raise
                    break
                elif event == "delta":
                    if not isinstance(value, str):
                        raise RuntimeError("invalid_text_delta")
                    self.last_delta_at = time.monotonic()
                    if first is None:
                        first = round(self.last_delta_at - self.started, 3)
                    if replace_partial:
                        replacement.append(value)
                    else:
                        self.answer += value
                        await self.emit("delta", value)
                elif event == "phase" and value == "thinking":
                    await self.emit("phase", "thinking")
                elif event == "tool":
                    await self.emit("tool", value)
        if result is None:
            raise RuntimeError("stream_interrupted")
        return result, first, replacement

    async def attempt(self, items, final, cap, count, *, text_recovery=False, replace_partial=False,
                      omit_tools=False, formatting=False):
        if formatting and not omit_tools:
            raise ValueError("format_requires_tool_free_call")
        if omit_tools and (not final or text_recovery or replace_partial):
            raise ValueError("invalid_terminal_attempt")
        route = {}
        if formatting:
            from .gemma import GemmaEditor
            editor = self.provider
            if isinstance(editor, GemmaEditor):
                route["editorModel"] = "gemma"
        meter = getattr(getattr(self.store, "store", self.store), "model_usage", None)
        with self.store.db() as db:
            self.guard(db)
            tools = [] if omit_tools else self.request_tools(items, final=final)
            # Stop can arrive on a different web while sources are being
            # prepared. Do not wait for the next heartbeat to notice it.
            if getattr(self.store, "common", False) and not db.execute(
                    "SELECT 1 FROM run_leases WHERE turn=? AND cancelled=0", (self.turn,)).fetchone():
                raise asyncio.CancelledError
            # Mark only an actual dispatch, after permission and input checks.
            # A new dispatch for a tool follow-up gets its own receipt.
            if meter:
                token = meter.attempts.start(db, self.owner, self.provider, self.row["created"], self.turn,
                                             editing=bool(route))
                if token:
                    self.usage_attempt = meter.attempts, token
        self.usage_wait = 0.
        self.received_usage = None
        start = time.monotonic()
        try:
            formatter = getattr(self.provider, "format_stream", None) if formatting else None
            events = (formatter(items, cap) if formatter else
                      self.provider.recover_tool_only(items, cap) if text_recovery else
                      self.provider.stream(items, tools, final, cap))
            result, first, replacement = await self.consume_stream(events, replace_partial)
        except (Exception, asyncio.CancelledError) as error:
            # Count interrupted attempts too. A later retry must not hide the
            # time already spent waiting for the provider.
            if isinstance(error, ProviderFailure) and self.received_usage is None:
                self.received_usage = error.usage
            measured = interrupted_usage(self.received_usage)
            self.receipts.append(dict(**route, operation="stream_interrupted", failureReason=failure_reason(error),
                                      **({"usage":measured} if measured else {}),
                                      modelStartSeconds=round(start - self.started, 4),
                                      seconds=round(time.monotonic() - start - self.usage_wait, 4)))
            raise
        finally:
            # A normal response was already counted before transport shutdown.
            # A provider failure may carry usage even without a response event.
            await self.account_attempt(self.received_usage)
        stream_end = time.monotonic() - self.usage_wait
        usage = result.get("usage") or {}
        self.remaining -= usage.get("total_tokens") or (count + cap)
        self.receipts.append(dict(
            **route, id=result.get("id"), request_id=result.get("request_id"),
            input_sha256=digest(dump(items).encode()),
            settings_sha256=digest(dump([getattr(self.provider, "instructions", GUIDE),
                                         tools, self.provider.key]).encode()),
            wire_input_sha256=result.get("wire_input_sha256"), model=result.get("model"),
            output_cap=cap, tool_choice="none" if final else "auto", text_recovery=text_recovery,
            incomplete_reason=(result.get("incomplete_details") or {}).get("reason"),
            seconds=round(stream_end-start, 3), first_delta_seconds=first,
            modelStartSeconds=round(start - self.started, 4),
            modelFirstTextSeconds=(max(0., round(first - (start - self.started), 3))
                                   if first is not None else None),
            last_delta_seconds=round(self.last_delta_at-self.started, 3) if self.last_delta_at is not None else None,
            stream_tail_seconds=round(stream_end-self.last_delta_at, 3) if self.last_delta_at is not None else None,
            terminal_wait_seconds=(round(self.response_at-self.last_delta_at, 4)
                                   if self.last_delta_at is not None and self.response_at is not None else None),
            stream_close_seconds=(round(stream_end-self.response_at, 4) if self.response_at is not None else None),
            reasoning_request=result.get("reasoning_request"),
            usage=usage, status=result.get("status"), types=[x["type"] for x in result["output"]]))
        if replace_partial and result["status"] == "completed":
            body = "".join(replacement)
            if not body.strip() or any(t["type"] == "function_call" for t in result["output"]):
                return result | {"status": "incomplete", "incomplete_details": {"reason": "invalid_replacement"}}
            with self.store.db() as db:
                self.guard(db)
            self.answer = body
            await self.emit("retry", "")
            await self.emit("delta", body)
        return result

    def length_retry(self, result, cap, items, with_tools, window):
        # No continuation, no tool replay, and no retry after a failed stream.
        larger = getattr(self.provider, "length_recovery_cap", 0)
        u = result.get("usage") or {}
        if (not larger or larger <= cap or self.params.web or result["status"] != "incomplete"
                or result.get("finish_reason") != "length"
                or (result.get("incomplete_details") or {}).get("reason") != "max_output_tokens"
                or u.get("output_tokens") != cap or type(u.get("input_tokens")) is not int
                or u["input_tokens"] <= 0 or u.get("total_tokens") != u["input_tokens"] + cap
                or result.get("discarded_tool_markup")
                or any(t["type"] not in {"lab_reasoning", "message"} for t in result["output"])):
            return None
        size = self.provider.recovery_size(items) if with_tools else u["input_tokens"]
        if size + larger > min(self.remaining, window):
            return None
        now = time.monotonic()
        last = self.receipts[-1]
        if now + max(5, last["seconds"]) >= self.deadline:
            # An acknowledged, entirely unstreamed length exit may leave too
            # little time for the one existing text-only retry. Never extend
            # an expired turn, tool access, or a partial response.
            if (not getattr(self.provider, "timed_empty_recovery", False)
                    or self.answer or last["first_delta_seconds"] is not None
                    or any(t["type"] != "lab_reasoning" for t in result["output"])
                    or not self.timer or self.timer.expired() or now >= self.deadline):
                return None
            extra = now - self.started
            scheduled = self.timer.when()
            if scheduled is None:
                return None
            self.timer.reschedule(scheduled + extra)
            self.deadline += extra
            last["recovery_extension_seconds"] = round(extra, 3)
        return larger, size

    def rescue(self, response, cap, window):
        usage = response.get("usage") or {}
        measured = usage.get("input_tokens")
        retry = getattr(self.provider, "empty_recovery_output_cap", 0)
        if (response["status"] == "incomplete" and not self.answer.strip()
                and (response.get("incomplete_details") or {}).get("reason") == "max_output_tokens"
                and not self.params.web and usage.get("output_tokens") == cap and retry > cap
                and type(measured) is int and measured + retry <= min(window, self.remaining)
                and time.monotonic() + max(5, self.receipts[-1]["seconds"]) < self.deadline
                and all(x["type"] in {"reasoning", "message"} and not x.get("content")
                        for x in response["output"])):
            return retry
        return 0

    async def _prepare_input(self, caps, soft):
        frames = await asyncio.to_thread(self.view)
        items = flatten(frames)
        input_room = min(caps.window, self.remaining) - caps.output
        reserve = min(32768, max(input_room // 8, min(self.tool_reserve, input_room // 3)))
        initial = min(caps.window, self.remaining) - caps.output - reserve
        partial = any("access" in rec for frame in frames for rec in frame.records)
        # fit can drop a native attachment. Never infer text-only eligibility afterwards.
        has_media = any(f.media for f in frames)
        estimated_media = has_media and not caps.exact_count and self.refill is not None
        refill = self.refill if not has_media or estimated_media else None
        # If the view must refer to an omitted range, leave room for both the
        # lookup and a subsequent answer. Do not reduce a complete view merely
        # to satisfy a nominal fraction of the provider's context.
        followup = min(initial, (self.remaining - reserve) // 2 - caps.output)
        bound = followup if refill and partial else initial
        measured = await self.measure(items, caps, min(bound, soft))
        removed = {}
        history = {}
        if measured > initial or (partial and measured > followup):
            if followup > self.overhead:
                initial = followup
            if refill:
                # A shallow snapshot, only for this request. fit removes keys, never edits rows.
                removed = {id(d): d.copy() for f in frames for d in f.records if "blocks" in d}
                history = {f.source: (f.question, f.answer) for f in frames[:-1] if f.addressable}
            frames, info = self.fit(frames, initial - self.overhead, self.params.target, as_frames=True,
                               estimated_size=measured-self.overhead if estimated_media else None)
            items = flatten(frames)
            self.receipts.append(info)
            measured = await self.measure(items, caps, min(initial, soft))
            if measured > followup:
                # A very long current request cannot be shortened. Do not silently
                # remove older sources when a single unabridged call fits instead.
                if (info.get("optional_records_omitted") and not info["reduced"]
                        and not info["omitted_turns"]):
                    # All originals are intact. Rebuilding the view would put the
                    # optional profile and catalogue back into the last free space.
                    complete, full_size = items, measured
                else:
                    complete = flatten(await asyncio.to_thread(self.view))
                    full_size = await self.measure(complete, caps, soft)
                if full_size + caps.output <= min(self.remaining, caps.window) and not partial:
                    removed.clear()
                    history.clear()
                    items, measured = complete, full_size
                    info.update(reduced=[], omitted_turns=0, used_full_view=True)
                    for field in ("summary", "summary_excerpts"):
                        info.pop(field, None)
                else:
                    return None
        # Never evict an earlier grant or consume space reserved for a tool result.
        if refill and (partial or history or removed):
            room = followup - measured
            if room > 0:
                stop = len(self.evidence.refs)
                proposal = await asyncio.to_thread(refill, self, frames, removed, history, room)
                if proposal:
                    expanded, audit = proposal
                    size = (await self.measure(expanded, caps, followup) if estimated_media
                            else limits(expanded) + self.overhead)
                    if size > followup and caps.exact_count:
                        # The original input already fits. A timeout on this optional
                        # count must not abort it, commit new handles or skip guard().
                        try:
                            async with asyncio.timeout(self.access.until - time.monotonic()):
                                size = await self.measure(expanded, caps, followup)
                        except (TimeoutError, APITimeoutError):
                            self.receipts.append(dict(operation="refill_count_unavailable"))
                    if size <= followup:
                        items, measured = expanded, size
                        self.receipts.append(audit)
                    else:
                        del self.evidence.refs[stop:]
        return items, measured

    async def execute(self):
        caps, _, soft = policy(self.provider)
        prepared = await self._prepare_input(caps, soft)
        if prepared is None and self.drop_optional_tools():
            # No input has been persisted or generation started. Rebuild once so
            # neither the menu nor the request contains an unusable lookup.
            self.receipts.append(dict(operation="optional_tools_omitted", output_cap=caps.output))
            self.evidence.refs.clear()
            self._tool_settings()
            prepared = await self._prepare_input(caps, soft)
        if prepared is None:
            self.status, self.error = "incomplete", "source_recovery_budget"
            return
        items, measured = prepared
        await self.save("input", [items[-1]])
        if self.params.correction:
            await self.save("correction", [{}])
        ids = set()
        retry = 0
        text_recovery = False
        prefix = None
        # Four tool rounds by default, final answer and at most one text recovery.
        # Allow one menu-only exchange without consuming a tool round.
        self.setup_rounds = 0
        for step in range(9):
            self.tool_round = step - self.setup_rounds
            round_limit = min(6, self.tool_round_limit())
            if self.tool_round >= round_limit + 2:
                break
            if step and not retry:
                measured = await self.measure(items, caps, min(soft, self.remaining - caps.output))
            cap = retry or caps.output
            if measured + cap > min(self.remaining, caps.window):
                self.status, self.error = "incomplete", "token_budget"
                return
            # Keep the byte ceiling for the actual request. For the separate
            # decision about another tool round, use the provider's measurement
            # of the unchanged, append-only prefix of *this turn* when available.
            reserve_estimate = measured
            if prefix and not retry and not caps.exact_count and not self.params.web:
                pos, used = prefix
                reserve_estimate = min(measured, used + limits(items[pos:]) + self.overhead)
                if measured + reserve_estimate + 2 * cap <= self.remaining < 2 * (measured + cap):
                    self.receipts.append(dict(operation="tool_reserve", observed=used,
                                              estimate=reserve_estimate, byte_bound=measured))
            final = bool(retry) or self.tool_round >= round_limit or time.monotonic() >= self.access.until or (
                measured + cap + 512 > caps.window) or (
                measured + reserve_estimate + 2 * cap > self.remaining)
            response = await self.attempt(items, final, cap, measured, text_recovery=text_recovery,
                                          replace_partial=bool(retry and self.answer.strip()))
            usage = response.get("usage") or {}
            seen = usage.get("input_tokens")
            prefix = ((len(items), seen) if not final and type(seen) is int and seen > 0
                      and (usage.get("total_tokens") or 0) >= seen else None)
            output = response["output"]
            if response["status"] != "completed":
                await self.save("incomplete_output", output)
                if not retry and not response.get("recovery_exhausted") and (
                        self.tool_round < round_limit or getattr(self.provider, "length_recovery_cap", 0)):
                    # A final call may already be a plain view of all tool results.
                    # Keep that exact prompt when only the output allowance failed.
                    reframe = bool(ids) and not response.get("tool_results_as_reference")
                    length = self.length_retry(response, cap, items, reframe, caps.window)
                    if length:
                        retry, measured = length
                        text_recovery = reframe
                        partial_chars = len(self.answer.strip())
                        self.receipts.append(dict(operation="output_recovery", previous_cap=cap,
                                                  next_cap=retry, finish_only=True, partial_chars=partial_chars))
                        if not partial_chars:
                            self.answer = ""
                            await self.emit("retry", "")
                        continue
                    # Provider emitted only wire markup instead of a body after a
                    # completed lookup. No partial prose, new tools or new instructions.
                    if (final and ids and not self.answer.strip() and not output and not self.params.web
                            and response["status"] == "incomplete"
                            and response.get("finish_reason") == "stop"
                            and (response.get("incomplete_details") or {}).get("reason") == "provider_tool_text_only"
                            and hasattr(self.provider, "recover_tool_only")
                            and time.monotonic() + max(5, self.receipts[-1]["seconds"]) < self.deadline):
                        size = self.provider.recovery_size(items)
                        if size + cap <= min(caps.window, self.remaining):
                            text_recovery, retry, measured = True, cap, size
                            self.answer = ""
                            await self.emit("retry", "")
                            self.receipts.append(dict(operation="tool_text_recovery", tools_enabled=False,
                                                      original_status="provider_tool_text_only"))
                            continue
                    retry = self.rescue(response, cap, caps.window)
                    if retry:
                        measured = response["usage"]["input_tokens"]
                        self.receipts.append(dict(operation="output_recovery", previous_cap=cap,
                                                  next_cap=retry, finish_only=True))
                        self.answer = ""
                        await self.emit("retry", "")
                        continue
                self.status = "incomplete"
                self.error = (response.get("incomplete_details") or {}).get("reason") or "provider_incomplete"
                return
            await self.save("output", output)
            items.extend(output)
            calls = [item for item in output if item["type"] == "function_call"]
            if not calls:
                for item in output:
                    for part in item.get("content") or []:
                        for a in part.get("annotations") or []:
                            if a.get("type") == "url_citation" and a["url"].startswith(("https://", "http://")):
                                self.evidence.cite(a["url"], "web", a.get("title") or a["url"])
                if self.answer.strip():
                    self.status = "completed"
                else:
                    self.status, self.error = "incomplete", "empty_body"
                return
            # A preamble to a tool request is not part of the final deliverable.
            if self.answer:
                self.answer = ""
                await self.emit("retry", "")
            if final:
                self.status, self.error = "incomplete", "unexpected_tool_call"
                return
            for call in calls:
                cid = call.get("call_id")
                if not isinstance(cid, str) or not cid or cid in ids:
                    raise ValueError("invalid_call_id")
                ids.add(cid)
            # Append only this response to the measured prefix. Do not charge an
            # estimated image a second time at its base64 transport size.
            used = measured + limits(output) - 1
            room = min(self.remaining, caps.window) - caps.output
            space = room - used
            for j, call in enumerate(calls):
                await self.emit("tool", call["name"])
                before = len(self.evidence.refs)
                tool_start = time.monotonic()
                try:
                    value, receipt = await self.access.run(call, j)
                finally:
                    self.tool_seconds += time.monotonic() - tool_start
                # Bound all tool outputs together. Do not cut a cell or return
                # a fragment as if it had been read in full.
                pending = len(calls) - j - 1
                if not caps.exact_count:
                    space += self.release_tool_space(call, value, space - 256 * pending)
                over = limits(value) + 1 > space - 256 * pending
                if over and caps.exact_count and self.tool_reserve and not pending:
                    # The wire bound can overestimate text. Only a complete set of
                    # tool outputs can be submitted to the provider's counter.
                    over = await self.measure([*items, value], caps, room) > room
                if over and (not caps.exact_count or self.tool_reserve):
                    del self.evidence.refs[before:]
                    value["output"] = dump({"error": "range_too_large", "hint": "Read a smaller interval."})
                    receipt["outcome"] = "range_too_large"
                space -= limits(value) + 1
                await self.save("tool", [value])
                self.receipts.append(receipt)
                items.append(value)
            if not self.setup_rounds and self.setup_only(calls):
                self.setup_rounds = 1

    def commit(self, db):
        """Optional turn-local changes, committed together with a successful answer."""

    async def finish(self):
        self.finalizing = True
        finalizing = time.monotonic()
        async with self.answer_db() as db:
            db.execute("begin immediate")
            try:
                current = db.execute("""SELECT status, cancelled, answer, refs, receipts FROM turns LEFT JOIN run_leases
                        ON run_leases.turn=turns.id WHERE id=? AND owner=?""",(self.turn,self.owner)).fetchone()
                if not current or current["status"]!="running":
                    db.rollback()
                    if (timing := active_timing.get()):
                        timing.failure = "turn_inactive"
                        timing.fallback = self.receipts
                    await self.emit("done",dict(turn=self.turn,status="interrupted"))
                    return
                if current["cancelled"]:
                    self.status, self.error = "cancelled", "stopped"
                self.guard(db)
                # Reuse only text already checkpointed for this member. Exclude
                # structured edits, private transcripts and other restricted input.
                if self.status in ("failed", "incomplete", "cancelled") and current["answer"]:
                    saved = json.loads(current["receipts"])
                    if any(item.get("operation") in ("partial_answer", "partial_compose") for item in saved):
                        self.answer = current["answer"]
                        self.evidence.refs = json.loads(current["refs"])
                        self.receipts.append(dict(operation="visible_fragment"))
                if self.status == "completed":
                    self.commit(db)
            except PermissionError as exc:
                reason = "editor_changed" if exc.args == ("editor_changed",) else "permissions_changed"
                if exc.args == ("stopped",):
                    reason = "stopped"
                self.answer, self.status, self.error = "", "cancelled", reason
                if exc.args == ("memory_changed",):
                    self.receipts.insert(-1, dict(operation="cancel_reason", error="memory_changed"))
                self.evidence.refs.clear()
                db.execute("delete from items where turn=?", (self.turn,))
            if self.status == "cancelled" and not any(r.get("operation") == "cancel_reason" for r in self.receipts):
                self.receipts.insert(-1, dict(operation="cancelled", error=self.error or "stopped"))
            # Admission validated ancestry and exact question equality. Keep the
            # relation on the local receipt, never in the question or model input.
            retry_of = getattr(self.params, "retry_of", None)
            if retry_of:
                if not self.receipts:
                    self.receipts.append(dict(operation="regenerate"))
                self.receipts[0]["retryOf"] = retry_of
            db.execute("update turns set answer=?,status=?,refs=?,receipts=? where id=? and owner=?",
                       (self.answer, self.status, dump(self.evidence.refs), dump(self.receipts),
                        self.turn, self.owner))
        index = getattr(self.store, "history_index", None)
        if index and self.status == "completed" and not self.params.web and not getattr(self.store, "studio", False):
            index.submit(self.owner, self.turn, self.row["epoch"])
            if getattr(self.access, "changes", None):
                index.submit_memories(self.owner)
        await self.emit("done", dict(turn=self.turn, status=self.status, error=self.error,
                                     commitSeconds=round(time.monotonic()-finalizing, 3),
                                     seconds=round(time.monotonic()-self.started, 3), receipts=self.receipts))


async def generate(store, owner, turn, params, provider, emit, *, run_factory: Callable[..., Run]=Run):
    cancelled = False
    if getattr(store, "common", False):
        # Preparing a member's scoped sources and tools performs blocking DB
        # work. Keep it off the HTTP loop just like the subsequent view read.
        # A running thread cannot be cancelled. Join it before finishing the
        # admitted turn, even if both a local stop and a lease notice arrive.
        preparing = asyncio.create_task(asyncio.to_thread(
            run_factory, store, owner, turn, params, provider, emit))
        while not preparing.done():
            try:
                await asyncio.shield(preparing)
            except asyncio.CancelledError:
                cancelled = True
        run = preparing.result()
    else:
        run = run_factory(store, owner, turn, params, provider, emit)
    try:
        if cancelled:
            run.status = "cancelled"
            return
        health = getattr(store,"model_health",None)
        if health and (reason := health.pause_reason(provider.key)):
            run.error = reason
            run.receipts.append(dict(operation="provider_paused",error=reason))
            return
        async with asyncio.timeout(TURN_SECONDS) as run.timer:
            await run.execute()
    except asyncio.CancelledError:
        run.status = "cancelled"
    except TimeoutError:
        run.status, run.error = "incomplete", "time_budget"
    except Exception as exc:
        # Never return provider response bodies, query contents or credentials in diagnostics.
        safe = getattr(exc, "code", None)
        if health:
            health.failure(getattr(run, "failed_provider_key", provider.key),safe)
        if safe == "provider_rate_limit":
            run.receipts.append(dict(operation="provider_rate_limit",
                                     seconds=round(time.monotonic()-run.started,3),
                                     retryAfter=getattr(exc, "retry_after", None)))
        elif safe in ("provider_price_limit", "approved_zdr_route_or_capability_unavailable",
                      "provider_route_or_model_unavailable"):
            run.receipts.append(dict(operation="provider_error", error=safe))
        run.error = safe if isinstance(safe, str) and safe.isidentifier() and len(safe) < 64 else type(exc).__name__
    finally:
        try:
            await run.finish()
        except (Exception, asyncio.CancelledError) as exc:
            # Keep failure diagnostics server-side even when no done event can be committed.
            if (timing := active_timing.get()):
                timing.fallback = run.receipts
                if isinstance(exc, StorageUnavailable):
                    timing.failure = "storage_unavailable"
                elif isinstance(exc, asyncio.CancelledError):
                    timing.failure = "task_cancelled"
                elif getattr(run, "finalizing", False):
                    timing.failure = "finalization_error"
                elif getattr(run, "writing", None) or (getattr(params,"onedit",None) or {}).get("writing"):
                    timing.failure = "skill_postprocess"
                else:
                    timing.failure = "postprocess"
            raise
