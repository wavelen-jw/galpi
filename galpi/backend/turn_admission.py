"""Validate a send and bind its initial source permissions in the caller's transaction.

No model calls here. The execution and commit paths still recheck live permissions.
"""
from dataclasses import dataclass
import json
from typing import Any

from fastapi import HTTPException

from .request_models import DirectSend, InputLimit, Send, input_limit, restricted_input
from .runtime import Luna
from .store import studio_turn


@dataclass(frozen=True, kw_only=True)
class TurnPolicy:
    provider: Any
    models: Any
    destinations: dict
    thread_only: bool
    limit: InputLimit | None
    writing_spec: Any
    guide_target: bool
    studio: bool
    plugin: bool


def check_request(state, owner, request: Send, *, preview, studio=False, plugin=False) -> TurnPolicy:
    """Resolve the destination and normalize this request before any chat or file write."""
    default_provider = provider = state.provider_for_owner(owner)
    selected = getattr(request, "model", None)
    models = getattr(state, "turn_models", None)
    if selected is not None:
        if models is None:
            raise HTTPException(403, "model_unavailable")
        provider = models.resolve(selected, owner)
    common = getattr(owner, "destinations", {})
    if common and provider.key not in common:
        raise HTTPException(403, "model_unavailable")
    thread_only = provider is not default_provider and not common
    automatic = getattr(request, "auto_tools", False)
    retry_of = getattr(request, "retry_of", None)
    resume_of = getattr(request, "resume_of", None)
    if isinstance(request, DirectSend) and request.shared_space is not None:
        if (not common or not automatic or studio or plugin or preview or request.parent
                or request.workspace or request.files or request.onedit or request.target
                or request.connector or request.connectors or request.auto_sources or request.web_first
                or request.writing_mode or retry_of or resume_of or restricted_input(request)):
            raise HTTPException(400, "shared_space_scope")
        thread_only = True
    if resume_of and (not isinstance(request, DirectSend) or not common or studio or retry_of or request.target or request.web or request.correction
                      or request.onedit or request.connector or request.connectors or restricted_input(request)):
        raise HTTPException(409, "resume_unavailable")
    if retry_of and (request.target or request.web or request.correction):
        raise HTTPException(400, "incompatible_retry_options")
    if isinstance(request, DirectSend) and request.web_first and (
            not automatic or retry_of or models is None or not models.allows_web_first(provider)):
        raise HTTPException(400, "incompatible_tool_options")
    if automatic and (selected is None or request.web or request.history or request.correction):
        raise HTTPException(400, "incompatible_tool_options")
    if not request.approve:
        raise HTTPException(403, "external_transfer_not_approved")
    if not request.text.strip():
        raise HTTPException(422, "empty_message")
    limit = input_limit(request) if isinstance(request, DirectSend) else None
    if isinstance(request, DirectSend) and limit:
        request.current_only = limit.mode == "current"
        if request.onedit and request.onedit.get("mode") == "working":
            # The open editor can auto-link a working copy. A one-turn
            # source restriction takes precedence over that default.
            request.onedit = None
            if automatic and request.writing_mode is None:
                request.writing_mode = "auto"
    if getattr(request, "writing_mode", None) is not None and (
        preview or not hasattr(state, "onedit") or request.web or request.correction
        or (request.onedit is not None and request.onedit != {"mode": "compose"}
            and request.onedit.get("mode") != "file")
    ):
        raise HTTPException(400, "incompatible_writing_options")
    # Directly referencing a visible answer can accompany a writing guide.
    # Target and attachment grants are checked inside the transaction.
    writing_spec = request.onedit.get("writing") if request.onedit and request.onedit.get("mode") == "compose" else None
    guide_target = isinstance(writing_spec, dict) and set(writing_spec) == {"key", "sha256"}
    if plugin:
        # A fresh explicit prompt using the same private-turn isolation.
        # No tools, parent, account history, writing guide or attachment lookup.
        if not common or not selected or not isinstance(request, DirectSend):
            raise HTTPException(403, "plugin_unavailable")
        request.current_only = True
    elif studio:
        # Only this endpoint may start an independent, non-personalized run.
        if (not common or not isinstance(request, DirectSend) or not automatic or not request.use_attached
                or request.parent or retry_of or request.target or request.writing_mode
                or not isinstance(writing_spec, dict) or "studio" not in writing_spec):
            raise HTTPException(400, "incompatible_writing_options")
        request.current_only = True
    elif isinstance(writing_spec, dict) and "studio" in writing_spec:
        raise HTTPException(400, "incompatible_writing_options")
    if plugin or studio:
        limit = input_limit(request)
    if request.onedit is not None and (preview or not hasattr(state, "onedit")
                                 or request.web or (request.target and not guide_target) or request.correction):
        raise HTTPException(403, "editor_unavailable")
    if preview and (request.web or request.files or request.history or len(request.text) > 8000):
        raise HTTPException(422, "preview_text_only")
    if request.web and not (models.allows_web(provider) if models is not None else provider.key == Luna.key):
        raise HTTPException(400, "local_web_disabled")
    if request.web and (request.parent or request.files or request.history or request.target or request.workspace):
        raise HTTPException(400, "web_requires_fresh_public_context")
    return TurnPolicy(provider=provider, models=models, destinations=common, thread_only=thread_only,
                      limit=limit, writing_spec=writing_spec, guide_target=guide_target,
                      studio=studio, plugin=plugin)


def _check_scope(db, store, state, owner, request: Send, policy: TurnPolicy):
    # The caller has confirmed that request.parent is still the current head.
    retry_of = getattr(request, "retry_of", None)
    limit = policy.limit
    if retry_of:
        turns = store.history(db, owner, request.parent)
        pos = next((i for i, t in enumerate(turns) if t["id"] == retry_of), None)
        if pos is None or turns[pos]["question"] != request.text or studio_turn(db, retry_of):
            raise HTTPException(409, "retry_unavailable")
        work = getattr(state, "work", None)
        if isinstance(request, DirectSend):
            receipts = json.loads(turns[pos]["receipts"])
            request.current_only |= any(r.get("currentOnly") for r in receipts)
            request.conversation_only |= any(r.get("sourceLimit") == "conversation" for r in receipts)
            limit = input_limit(request)
        if limit and set(request.files) != set(json.loads(turns[pos]["attachments"])):
            raise HTTPException(409, "retry_unavailable")
        if work and (not limit or limit.mode == "conversation"):
            request.target = work.branch_target(db, turns[pos], turns[:pos])
        if request.onedit is not None and request.target and not policy.guide_target:
            raise HTTPException(403, "editor_unavailable")
    # A branch-local target is checked against the filtered view below.
    # Attached writing examples are independently verified by writing.bind.
    if limit:
        attached_examples = request.onedit and "writing" in request.onedit and not policy.guide_target and not policy.studio
        if (request.web or (request.onedit and request.onedit.get("mode") != "compose")
                or (limit.mode != "conversation" and (request.target or attached_examples))):
            raise HTTPException(400, "conflicting_source_scope")


def _attachments(db, store, state, owner, request: Send, parent, policy: TurnPolicy, one, direct_chat, checked):
    """Check visible sources before granting a new unsent edition for this turn."""
    resume_of = getattr(request, "resume_of", None)
    workspace = (request.workspace or "").strip().casefold()
    if parent is not None:
        parent_scope = parent["workspace"]
        if workspace and workspace != parent_scope:
            raise HTTPException(409, "workspace_requires_new_chat")
        workspace = parent_scope
    request.files = list(dict.fromkeys(request.files))
    work = getattr(state, "work", None)
    if (getattr(state, "local_file_access", False) and not request.web
            and "history" not in request.model_fields_set):
        request.history = bool(db.execute(
            "select personalize from users where id=?", (owner,)).fetchone()[0])
    allowed = None
    if work:
        eligible = (db.execute("select personalize from users where id=?", (owner,)).fetchone()[0]
                    if getattr(request, "auto_tools", False) else request.history)
        allowed = work.spaces(db, owner, workspace, eligible and not policy.thread_only)
    resume_blocked = None
    if policy.destinations:
        if work is None or not hasattr(store, "live_sources"):
            raise HTTPException(403, "model_unavailable")
        masked = work.accounts.blocked(db, owner, policy.destinations[policy.provider.key])
        limited = work.accounts.blocked_live(db, owner, store.live_sources, policy.provider.key, workspace)
        if limited.intersection(request.files) or request.target in limited or resume_of in limited:
            raise HTTPException(403, "connected_source_unavailable")
        if masked.intersection(request.files) or request.target in masked or resume_of in masked:
            raise HTTPException(403, "previous_private")
        if resume_of:
            resume_blocked = masked | limited
    originals = set()
    for sid in request.files:
        source = one(db, "sources", sid, owner)
        access = source["approved"]
        originals.add(source["hash"])
        if work:
            work.attachment(db, sid, workspace, allowed, access is None)
        if direct_chat and isinstance(request, DirectSend) and request.use_attached and access is None:
            # Only a new, unsent edition. Never override an explicit denial
            # (0). This grant rolls back with the turn if any check fails.
            if not policy.thread_only:
                db.execute("update sources set approved=1 where owner=? and id=? and approved is null",
                           (owner, sid))
        elif not access:
            raise HTTPException(403, "file_transfer_not_approved")
    if checked is not None and not originals.issubset(checked):
        raise HTTPException(503, "attachment_storage_unavailable")
    return workspace, resume_blocked


def offers_handoff(policy: TurnPolicy, request: Send) -> bool:
    """Only offer member actions on ordinary automatic chat turns."""
    return bool(
        policy.destinations and getattr(request, "auto_tools", False)
        and not (getattr(request, "resume_of", None) or policy.studio or policy.plugin or request.target or policy.writing_spec)
        and (not request.onedit or request.onedit.get("mode") == "file")
    )


def offers_collection(state, policy: TurnPolicy, request: Send) -> bool:
    return offers_handoff(policy, request) and bool(getattr(getattr(state, "team_link", None), "panel", None))


def admit_sources(db, store, state, owner, request: Send, parent, policy: TurnPolicy, *, one, invalidate, direct_chat, checked=None, verified=None):
    """Keep attachment consent, connector claims, and target validation atomic with turn creation."""
    _check_scope(db, store, state, owner, request, policy)
    workspace, resume_blocked = _attachments(db, store, state, owner, request, parent, policy, one, direct_chat, checked)
    resume_of = getattr(request, "resume_of", None)
    if request.correction:
        invalidate(db, owner)
    epoch, personal = db.execute("select epoch,personalize from users where id=?", (owner,)).fetchone()
    if getattr(request, "auto_tools", False):
        # The preference belongs to the chat's home. Visiting models
        # get the same branch policy label but never other chats.
        request.history = bool(personal)
    team = getattr(request, "shared_space", None)
    if team:
        from ..sharing import space_proof
        proof = space_proof(db, owner, team, policy.provider.key.rsplit("/", 1)[0].rstrip("/"))
        if not proof:
            raise HTTPException(403, "shared_space_denied")
        request.history = False
    key = policy.provider.key + f"/history={int(request.history)}/web={int(request.web)}"
    turn_store = store
    if getattr(request, "model", None) is not None or policy.destinations:
        if policy.models is None:
            raise HTTPException(403, "model_unavailable")
        turn_store = policy.models.view(store, db, owner, request, epoch, key, workspace, policy.thread_only)
        if team:
            turn_store.shared_space = (team, proof)
            turn_store.auto_memory = False
            turn_store.auto_tools = False
        turn_store.collection_enabled = not team and offers_collection(state, policy, request)
        if not team and offers_handoff(policy, request) and owner.startswith("@account-"):
            from .. import works_auth, works_government
            if works_government.enabled():
                try:
                    profile = works_government.resolve(store, owner.removeprefix("@account-"), db=db)
                    features: set[str] = set(getattr(profile, "features", ()))
                    if not turn_store.collection_enabled:
                        features.discard("remind")
                    elif "dispatch" in features:
                        features.add("remind")
                    turn_store.works_offers = sorted(features - {"reply","forward","event_update","event_delete","post_upload","post_download","big_download","post_files","mapping","body","download","sync","dispatch"})
                except works_auth.Interrupted:
                    pass
        if resume_of:
            from ..partial import resume
            if resume_blocked is None:
                raise HTTPException(409, "resume_unavailable")
            turn_store.partial_answer = resume(db, owner, parent, request, key, epoch, resume_blocked)
        if policy.studio:
            turn_store.auto_memory = False
            turn_store.studio = True
    elif work := getattr(state, "work", None):
        turn_store = work.view(store, db, owner, request, epoch, key, workspace)
    if isinstance(request, DirectSend) and (request.connector is not None or request.connectors):
        selected = request.model
        writing_spec = policy.writing_spec
        registry = getattr(getattr(store, "live_sources", None), "registry", None)
        trial = (isinstance(writing_spec, dict) and writing_spec.get("studio") in ("test", "control"))
        selections = [request.connector] if request.connector else request.connectors
        if (not policy.destinations or not registry or not selected or (policy.studio and (not trial or len(selections) != 1))
                or (request.connector and request.connectors)
                or request.web or request.retry_of or request.correction):
            raise HTTPException(400, "incompatible_connector")
        registry.bind(db, turn_store, selections, selected, question=request.text, verified=verified)
        if getattr(turn_store, "private_transcript", False) and (policy.plugin or getattr(request, "web_first", False)):
            raise HTTPException(400, "incompatible_connector")
    if request.target and (
        request.correction
        or not any(
            t["id"] == request.target
            and t["access"] in ("raw", "shared") and t["answer"] is not None
            for t in turn_store.admitted(db, owner, request.parent, epoch, key, workspace)
        )
    ):
        raise HTTPException(409, "target_unavailable")
    return turn_store, key, epoch, workspace
