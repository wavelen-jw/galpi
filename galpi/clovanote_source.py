"""Member-only, file-declared ClovaNote connector on three pinned internal routes."""
import json

from starlette.exceptions import HTTPException

from . import connector_ca, connector_clovanote as notes, connector_logins as logins
from .backend.store import digest
from .institution_oidc import Denied, Unavailable
from .connector_adapter import MAX_RESULTS, request_bytes
from .connector_config import _unique
from .connector_network import operation_url
from .skills import Scope


def routes(origin):
    base = origin + "/v1.0/users/{userId}/ainote/"
    return {"list": base + "notes", "search": base + "search", "read": base + "notes/{noteId}"}


def configure(item, raw, profile, network):
    """No operator token or member data is usable as a startup probe."""
    origin = str(network.endpoint(item["endpoint"]).copy_with(path="", query=None)).rstrip("/")
    targets = routes(origin)
    if (network.allow_public or profile.get("protocol") != "works-clovanote"
            or profile["audience"] != origin or set(targets.values()) != set(profile["endpoints"])
            or item["endpoint"] != targets["list"] or "operations" in item or item["kind"] != "get"
            or item["audience"] != "selected" or len(item["orgs"]) != 1 or item["users"]
            or any(k in raw for k in ("secret_file", "test_query", "test_values", "test_read_values"))
            or not all(network.internal(s) for s in targets.values())
            or len({network.binding(s) for s in targets.values()}) != 1):
        raise ValueError
    item.update(_clovanote=notes.identifier(raw["clovanote_workspace"]), _paths=targets,
                _pins=[network.fingerprint(s) for s in targets.values()],
                search_param="query", read_param="noteId")


def fetch(registry, item, scope, action, value, check):
    from .oauth_sessions import member_grant

    uid = scope.owner.rsplit("-", 1)[-1]
    grant = member_grant(registry, item)
    user = notes.identifier(grant["sub"])
    if (registry.provider.links.get(user) != uid or grant["resource"] != item["oauth"]
            or grant["stamp"] != item["_oauth"]):
        raise ValueError("secret_missing")
    params = {"userId": user}
    query = cursor = ""
    if action in ("read","attendees"):
        params["noteId"] = notes.identifier(value)
        op = "read"
    elif action == "search":
        query, cursor = value
        op = "search" if query else "list"
    else:
        raise ValueError("remote_format")
    address = item["_paths"][op]
    transport = connector_ca.transport(registry, item, address)
    url = operation_url(address, params, transport)
    if op != "read":
        url = url.copy_set_param("count", str(MAX_RESULTS))
        if query:
            url = url.copy_set_param("query", query)
        if cursor:
            url = url.copy_set_param("cursor", cursor)
    if check:
        check()
    raw = request_bytes(url, {"Authorization": "Bearer " + grant["access"]}, transport)
    data = json.loads(raw, object_pairs_hook=_unique)
    workspace = item["_clovanote"]
    if action == "attendees":
        return [notes.parse_attendees(data,user,workspace,value)]
    if action == "read":
        rows = [notes.parse_note(data, user, workspace, value)]
    else:
        rows = notes.parse_list(data, user, workspace)
        meta = data.get("responseMetaData") or {}
        if not isinstance(meta, dict):
            raise ValueError("remote_format")
        after = meta.get("nextCursor")
        if after:
            if not rows or not isinstance(after, str) or len(after) > 2048 or not after.isprintable():
                raise ValueError("remote_format")
            # The page token stays on the server with the original query and grant.
            rows[0]["page"] = [digest(query.encode()), after]
    for row in rows:
        # No invitation URL, raw enterprise identifiers or caller-controlled links.
        row["url"] = ""
    return rows


def preflight(registry, owner, request, tokens):
    """Re-read only selected notes outside the admission transaction.

    Proofs stay local to this one send and are compared again under the admission lock.
    """
    invalid = HTTPException(409, "connector_selection_expired")
    model = request.model
    uid = owner.rsplit("-", 1)[-1]
    with registry.store.db() as db:
        workspace = (request.workspace or "").strip().casefold()
        if request.parent:
            parent = db.execute("SELECT workspace FROM turns WHERE id=? AND owner=?",
                                (request.parent, owner)).fetchone()
            if not parent or workspace and workspace != parent[0]:
                raise invalid
            workspace = parent[0]
        row = db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()
        if not row:
            raise invalid
        scope = Scope(owner, workspace, "", row[0], False, False)
        selected = registry._selections(db, scope, model, tokens)
        if len(selected) != len(set(tokens)):
            raise invalid
    proofs = {}
    for token, (bound, payload) in selected.items():
        if not bound.get("_clovanote"):
            continue
        hit = json.loads(payload)
        if not _unchanged(registry, uid, bound, scope, hit, hit["locator"]):
            raise invalid
        proofs[token] = (bound["_grant"], hit["version"])
    return proofs


def _unchanged(registry, uid, bound, scope, hit, locator):
    from .connectors import Problem
    from .oauth_sessions import _ensure
    try:
        _ensure(registry, bound["_secret"], uid, bound["oauth"], bound["_oauth"])
        records, error = registry._remote(bound, "read", locator, scope)
    except (Denied, Unavailable, Problem):
        return False
    if error in ("자료원 응답 오류 (HTTP 401)", "자료원 응답 오류 (HTTP 403)"):
        # Never retire a new authorization created during an old request.
        with registry.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = logins.current(registry, db, uid, bound)
            retired = logins.revoke(db, bound["id"], uid) if current and current["_grant"] == bound["_grant"] else []
        logins.discard(registry, retired)
    return (not error and len(records) == 1 and records[0]["version"] == hit["version"]
            and records[0]["body"] == hit["body"])


def verify_citation(registry, owner, key, revision, workspace, epoch, content):
    from .connectors import _one

    invalid = HTTPException(404, "reference_unavailable")
    uid = owner.rsplit("-", 1)[-1]
    with registry.store.db() as db:
        item = _one(db, key)
        if not item or not item.get("_clovanote") or not registry.provider:
            raise invalid
        bound = logins.current(registry, db, uid, item)
        if not bound or bound["_grant"] != revision:
            raise invalid
    try:
        locator = registry.provider.open(content["version"], content["_note"])
    except Denied:
        raise invalid from None
    scope = Scope(owner, workspace, "", epoch, False, False)
    if not _unchanged(registry, uid, bound, scope, content, locator):
        raise invalid


def committed_stream(run):
    """Do not publish or persist a private draft before its final authorization check."""
    send = run.emit

    async def emit(kind, data):
        if kind in ("delta", "retry"):
            return
        if kind == "done" and data["status"] == "completed" and run.answer:
            await send("delta", run.answer)
        await send(kind, data)

    return emit


def revalidate(run, final):
    """Renew outside write transactions. A local OAuth lease alone cannot prove note access."""
    from .connectors import _one
    from .oauth_sessions import _ensure

    view = run.store
    registry = getattr(view.store.live_sources, "registry", None)
    owner, workspace, epoch = run.owner, run.row["workspace"], run.row["epoch"]
    uid = owner.rsplit("-", 1)[-1]
    model = owner.destinations.get(run.provider.key)
    notes_to_check = [r for r in view.connector_records if "_note" in r]
    if not notes_to_check or not registry or not registry.provider or not model:
        raise PermissionError("permissions_changed")
    renew = {}
    with registry.store.db() as db:
        for record in notes_to_check:
            _, key, grant = record["claim"].split(".")
            if key in renew:
                continue
            item = _one(db, key)
            if not item or not item.get("_clovanote") or not registry.allowed(item, uid, model):
                raise PermissionError("permissions_changed")
            bound = logins.current(registry, db, uid, item)
            if bound and bound["_grant"] == int(grant):
                continue
            handle = logins.renewal(registry, db, uid, item, int(grant))
            if not handle:
                raise PermissionError("permissions_changed")
            renew[key] = (handle, item)
    if not renew and not final:
        return
    try:
        for handle, item in renew.values():
            _ensure(registry, handle, uid, item["oauth"], item["_oauth"])
        for record in notes_to_check:
            _, key, grant = record["claim"].split(".")
            verify_citation(registry, owner, key, int(grant), workspace, epoch, record)
    except (Denied, Unavailable, HTTPException):
        raise PermissionError("permissions_changed") from None
