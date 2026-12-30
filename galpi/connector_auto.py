"""Turn-local, consent-gated use of the built-in public connectors."""
import asyncio
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

from . import connector_aggregate, connector_auto_inputs as inputs, connector_preferences as preferences
from .connectors import Problem, _arguments, _reference, _snapshot, _sources
from .connector_projection import project
from .connector_openlaw import reference_detail

# Only interactive automatic search/read. Explicit connector requests and
# statistical aggregation keep their own limits. Exclude model time.
LOOKUP_SECONDS = 8.0
TURN_LOOKUP_SECONDS = 12.0

TOOLS = frozenset(("search_public", "read_public", "kosis_values"))


def admit(db, view, owner, request, chat, workspace, policy):
    registry = getattr(getattr(view.store, "live_sources", None), "registry", None)
    if not registry or not registry.configuration.internet_defaults or not owner.startswith("@account-"):
        return
    uid = owner.removeprefix("@account-")
    groups = request.auto_sources
    if groups is not None and not request.parent:
        # Save even an empty choice with the first send, including a first
        # message restricted to a file. Never widen a pre-existing chat setting.
        preferences.first_choice(db, uid, chat, groups)
    if (policy.limit or policy.thread_only or policy.writing_spec or request.web or request.web_first
            or request.correction or request.target or request.retry_of or request.resume_of
            or request.connector or request.connectors
            or request.onedit and request.onedit.get("mode") not in ("file", "compose")):
        return
    scope = uid, request.model, chat, workspace
    allowed = preferences.eligible(registry, db, *scope)
    if groups is not None:
        allowed = {key: item for key, item in allowed.items() if preferences.GROUPS[key] in groups}
    if allowed and not inputs.sensitive(request.text):
        view.public_lookup = PublicLookup(registry, scope, allowed)


class PublicLookup:
    def __init__(self, registry, scope, allowed):
        self.registry = registry
        self.scope = scope
        self.allowed = allowed
        self.tools = inputs.offer(set(allowed))
        self.offered = set()
        self.used = set()
        self.hits = {}
        self.pending = None
        self.calls = 0
        self.remaining = TURN_LOOKUP_SECONDS
        self.attempted = set()
        self.exhausted = False
        self.private_input = False

    def guard(self, db):
        if self.used:
            current = preferences.eligible(self.registry, db, *self.scope)
            for key in self.used:
                item = current.get(key)
                if not item or any(item[k] != self.allowed[key][k] for k in ("id", "revision")):
                    raise PermissionError("source_changed")

    def _known_table(self, values, question):
        org, table = values["orgId"], values["tblId"]
        for key, hit in self.hits.values():
            if key == "kosis-search":
                codes = parse_qs(urlsplit(hit["url"]).query)
                if codes.get("orgId") == [org] and codes.get("tblId") == [table]:
                    return True
        return {org, table} <= set(re.findall(r"[A-Za-z0-9_-]+", question))

    def menu(self, tools, question):
        if self.exhausted or self.calls >= 8 or len(self.hits) >= 20:
            tools = [t for t in tools if t.get("name") not in TOOLS]
        readable = any(h.get("locator") for _, h in self.hits.values())
        tables = any(k == "kosis-search" for k, _ in self.hits.values())
        codes = tables or (re.search(r"[0-9]{3}", question) and re.search(r"[A-Za-z][A-Za-z0-9_-]+", question))
        visible = [t for t in tools if (readable or t.get("name") != "read_public")
                   and (codes or t.get("name") != "kosis_values")]
        self.offered = TOOLS.intersection(t.get("name") for t in visible)
        return visible

    def _plan(self, name, args, question):
        if name == "search_public":
            key, values = inputs.search(args, question)
            return key, "search", _arguments(self.allowed[key], "search", values), None
        if name == "read_public":
            key, hit = self.hits[args["result"]]
            values = inputs.read(args, key)
            if not hit.get("locator") or not self.registry._can_read(self.allowed[key]):
                raise ValueError
            return key, "read", _arguments(self.allowed[key], "read", values, hit["locator"]), hit
        values = inputs.statistics(args, private_context=question if self.private_input else None)
        if not self._known_table(values, question):
            raise ValueError
        plan = connector_aggregate.plan(self.allowed["kosis-data"], self.registry.network, dict(values=values))
        return "kosis-data", "aggregate", plan, None

    async def execute(self, access, name, args):
        if name not in self.offered or self.calls >= 8 or len(self.hits) >= 20:
            raise PermissionError
        self.calls += 1
        if not self.hits:
            self.private_input |= access.private_input
        question = access.row["question"]
        try:
            key, action, value, selected = self._plan(name, args, question)
        except (Problem, KeyError, TypeError, ValueError):
            return {"error": "invalid_public_lookup"}
        started = time.monotonic()
        deadline = access.until
        if action != "aggregate":
            # Keep duplicate calls in a model batch from querying the same
            # endpoint twice. Never reuse evidence across requests.
            identity = (key, action, tuple(sorted(args.items())))
            if self.exhausted or identity in self.attempted:
                self.exhausted = True
                return {"error": "public_lookup_repeated"}
            self.attempted.add(identity)
            deadline = min(deadline, started + min(LOOKUP_SECONDS, self.remaining))
        item = self.allowed[key]
        stopped = threading.Event()
        self.used.add(key)

        def check():
            if stopped.is_set() or time.monotonic() >= deadline:
                raise TimeoutError
            with self.registry.store.db() as db:
                access.guard(db)
                if not db.execute("SELECT 1 FROM run_leases WHERE turn=? AND cancelled=0",
                                  (access.row["id"],)).fetchone():
                    raise PermissionError("stopped")

        def fetch():
            check()
            return self.registry._remote(item, action, value, selected=selected, check=check)

        try:
            async with asyncio.timeout(deadline - time.monotonic()):
                hits, error = await asyncio.to_thread(fetch)
            check()
        except TimeoutError:
            self.exhausted = True
            return {"error": "public_lookup_timeout"}
        except Problem:
            return {"error": "public_lookup_unavailable"}
        finally:
            stopped.set()
            if action != "aggregate":
                self.remaining -= time.monotonic() - started
                if self.remaining <= 0:
                    self.exhausted = True
        if error:
            return {"error": "public_lookup_unavailable"}
        # Only expose the citation fields. Keep locators, credentials and raw
        # statistical rows outside the model conversation.
        results, staged = [], []
        for hit in hits[:min(3, 20 - len(self.hits))]:
            record = dict(_snapshot(hit), name=item["name"], _automatic=True,
                          claim=f"C.{item['id']}.{item['revision']}")
            if "statistics" in record:
                record["body"] = project(record, question)
            ref = "S" + str(len(access.evidence.refs) + len(results) + 1)
            result = dict(_reference(record), ref=ref, source_name=item["name"],
                          can_read=bool(action == "search" and hit.get("locator") and self.registry._can_read(item)))
            body = record["body"]
            if isinstance(body, str) and len(body) > 12000:
                result.update(body=body[:12000], truncated=True)
            results.append(result)
            staged.append((ref, key, hit if result["can_read"] else record, record))
        output = dict(results=results)
        if results:
            self.pending = output, staged
        return output

    def accept(self, access, result):
        # The engine may replace oversized output with an error. Issue neither
        # a citation nor a readable reference for results the model never saw.
        if self.pending is None:
            return
        expected, staged = self.pending
        self.pending = None
        if result != expected:
            return
        view = access.evidence.store
        records = tuple(getattr(view, "connector_records", ())) + tuple(r for _, _, _, r in staged)
        sources = list(_sources(access.row["id"], records))[-len(staged):]
        for (expected_ref, key, hit, _), (source, record) in zip(staged, sources, strict=True):
            title = record["name"] + " · " + record["title"]
            ref = access.evidence.cite(source, "자료원 조회", title)
            if ref != expected_ref:
                raise PermissionError("source_changed")
            access.evidence.refs[int(ref[1:])-1].update(version=record["version"], **reference_detail(record))
            self.hits[ref] = key, hit
        view.connector_records = records
        access.public_only = True

    def record_use(self, db):
        from .tool_market_store import record_use
        for key in sorted({key for key, _ in self.hits.values()}):
            record_use(db, self.scope[0], "connector", self.allowed[key]["id"])
