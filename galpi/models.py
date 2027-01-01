"""Trusted, server-side model bindings for the Galpi composer.

The adapter owns the wire protocol, limits, credentials and reasoning state.
Only names and tested UI capabilities go to the browser.
"""
from dataclasses import dataclass
import logging
import re
import time
from types import MappingProxyType

from starlette.exceptions import HTTPException

from galpi.backend.runtime import Luna
from galpi.backend.store import digest


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    service: str
    destination: str
    scoped_writing: bool = False
    public_web: bool = False
    accounts: frozenset[str] | None = None

    def __post_init__(self):
        if (not all(isinstance(s, str) and s.strip() for s in (self.id, self.name, self.service, self.destination))
                or not re.fullmatch(r"[a-z][a-z0-9_]*", self.id) or self.id in ("session", "assets", "api")
                or "/history=" in self.destination
                or type(self.scoped_writing) is not bool or type(self.public_web) is not bool):
            raise ValueError("invalid_model_profile")
        if self.id == "inkling" and self.accounts is None:
            raise ValueError("invalid_model_accounts")
        if self.accounts is not None:
            from .account_mail import AccountError, address
            try:
                if type(self.accounts) is not frozenset or any(address(email)!=email for email in self.accounts):
                    raise ValueError("invalid_model_accounts")
            except AccountError:
                raise ValueError("invalid_model_accounts") from None

    def matches(self, key):
        if not isinstance(key, str):
            return False
        # The existing Solar key ends in an account-bound fingerprint. Keep
        # that exact key for execution, never accept just its public name.
        if self.destination.endswith("/"):
            suffix = key.removeprefix(self.destination)
            return key.startswith(self.destination) and bool(re.fullmatch(r"[a-zA-Z0-9_-]+", suffix))
        return key == self.destination

    @property
    def compact_first(self):
        return self.scoped_writing and self.id in ("luna", "inkling", "solar")

    @property
    def web_first(self):
        from . import search_web
        return self.compact_first and (self.public_web or search_web.configured())

    def public(self):
        return dict(id=self.id, name=self.name, service=self.service, web=self.public_web,
                    webFirst=self.web_first)


LUNA = Model("luna", "GPT-6 Luna", "OpenAI", Luna.key, scoped_writing=True, public_web=True)
SOLAR = Model("solar", "Solar Mini 4.5", "Upstage", "comparison/solar-mini-4-5-261203/", scoped_writing=True)
DEFAULTS = (LUNA, SOLAR)


def features(store, provider):
    """Same policy for hosted turns and single-adapter local evaluations."""
    profiles = getattr(store, "model_profiles", DEFAULTS)
    return next((m for m in profiles if m.matches(provider.key)), None)


class Destinations:
    # Existing .galpi and Store.bind_destination identity. Adding a model
    # must never change the ownership or revoke grants of an existing user.
    key = "work/openai-gpt-6-luna+upstage-solar-mini-4-5-261203/1"

    def __init__(self, bindings):
        from .closed_models import Documents, Internal, SLOTS
        specs, providers = {}, {}
        for spec, provider in bindings:
            if (not isinstance(spec, Model) or spec.id in specs
                    or not spec.matches(getattr(provider, "key", None))
                    or not callable(getattr(provider, "stream", None))):
                raise ValueError("invalid_work_destination")
            # No aliases of a reserved identity, overlapping routes or
            # wildcard destinations for a newly installed adapter.
            if ((spec not in DEFAULTS and spec.destination.endswith("/"))
                    or any(m != spec and (m.id == spec.id or m.matches(provider.key)) for m in DEFAULTS)
                    or any(m.matches(provider.key) or spec.matches(providers[m.id].key)
                           for m in specs.values())):
                raise ValueError("conflicting_work_destination")
            if ((spec.id == "offline") != (type(provider) is Documents)
                    or (spec.id in SLOTS) != (type(provider) is Internal)):
                raise ValueError("reserved_closed_model_id")
            specs[spec.id] = spec
            providers[spec.id] = provider
        if not specs:
            raise ValueError("empty_work_destinations")
        self.closed = "offline" in providers
        if any(m in SLOTS for m in providers) and not self.closed or (
                self.closed and set(providers) - {"offline", *SLOTS}):
            raise ValueError("invalid_closed_bindings")
        self.profiles = tuple(specs.values())
        self.account_schema = False
        self._specs = specs
        self.allowed = MappingProxyType(providers)
        self._keys = {name: provider.key for name, provider in providers.items()}

    def bind(self, store):
        self.account_schema = False
        disabled = set()
        # New ids have their own empty library. Never reassign a retired
        # id's data to another endpoint on a later restart. No schema change.
        with store.db() as db:
            for spec in self.profiles:
                if spec in DEFAULTS:
                    continue
                name = "work.model." + spec.id
                pin = digest(spec.destination.encode())
                db.execute("INSERT OR IGNORE INTO settings(name,value) VALUES (?,?)", (name, pin))
                if db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()[0] != pin:
                    if spec.id != "inkling" or len(self.profiles)==1:
                        raise ValueError("changed_work_destination")
                    logging.getLogger(__name__).error("Inkling disabled: changed_work_destination")
                    disabled.add(spec.id)
        if disabled:
            self.__init__([(s,self.allowed[s.id]) for s in self.profiles if s.id not in disabled])
        self.paused = {}
        store.model_health = self
        store.model_profiles = self.profiles
        self._db = store.db
        if self.closed:
            for slot, provider in self.allowed.items():
                if slot != "offline":
                    provider.db = store.db

    def failure(self,key,reason):
        # Never switch to another destination, or pause on per-user limits.
        if reason in ("provider_price_limit", "approved_zdr_route_or_capability_unavailable",
                      "provider_route_or_model_unavailable", "provider_route_mismatch",
                      "provider_key_rejected", "solar_45_snapshot_unavailable"):
            self.paused[key]=(time.monotonic()+60, reason)

    def pause_reason(self,key):
        until,reason=self.paused.get(key,(0,None))
        return reason if until>time.monotonic() else None

    def blocks_request(self, model, path):
        route = path.rstrip("/")
        return self.closed and model == "offline" and (
            route.endswith("/send") or route in ("/api/plugins/run", "/api/skill-studio/run"))

    def available(self, email=None):
        if self.closed:
            return {"offline": self.allowed["offline"]}
        return {m.id:self.allowed[m.id] for m in self.profiles
                if m.accounts is None or email in m.accounts}

    def closed_grants(self, db, uid, legacy):
        """Keep allowlists separate from both live availability and public-site grants."""
        row = db.execute("SELECT value FROM settings WHERE name=?", ("work.closed.models."+uid,)).fetchone()
        if row:
            return row[0].split(",") if row[0] else []
        return [] if legacy is not None else [k for k in self.allowed if k != "offline"]

    def assigned(self, db, uid):
        if not self.closed:
            return list(self.for_workspace(db, uid))
        row = db.execute("SELECT value FROM settings WHERE name=?", ("work.models."+uid,)).fetchone()
        return self.closed_grants(db, uid, row[0] if row else None)

    def visible(self, granted):
        if self.closed and len(granted) > 1:
            return {k:v for k,v in granted.items() if k != "offline"}
        return granted

    def for_workspace(self, db, uid):
        if not self.account_schema and not db.execute(
            "SELECT 1 WHERE to_regclass('galpi_accounts') IS NOT NULL"
        ).fetchone():
            return self.available()
        row = db.execute("""SELECT email, s.value FROM galpi_accounts
                            LEFT JOIN settings s ON s.name=?
                            WHERE workspace=? AND first_login IS NOT NULL""",
                         ("work.models."+uid, uid)).fetchone()
        if self.closed:
            from .closed_models import state
            active = state(db)["active"]
            # The editor's account-storage route survives changing the AI gateway.
            ids = self.closed_grants(db,uid,row[1]) if row else []
            return self.available() | {k:v for k,v in self.allowed.items()
                                      if k in ids and k != "offline" and active.get(k) == v.key}
        return self.open_grants(row[0], row[1]) if row else self.available()

    def open_grants(self, email, selection):
        """Resolve the current public-site account row, including explicit denial."""
        if self.closed:
            raise RuntimeError("closed_grants_required")
        if selection is None:
            return self.available(email)
        ids = selection.split(",")
        return {k:v for k,v in self.allowed.items() if k in ids}

    def get(self, owner):
        model = getattr(owner, "model", None) or owner.partition("-")[0]
        if model not in self.allowed:
            raise HTTPException(403)
        return self.resolve(model, owner)

    def resolve(self, model, owner=None):
        if model not in self.allowed:
            raise HTTPException(422, "model_unavailable")
        if self._specs[model].accounts is not None or self.closed and model != "offline":
            if owner is None:
                raise HTTPException(403, "model_unavailable")
            with self._db() as db:
                if model not in self.for_workspace(db, str(owner).rsplit("-",1)[-1]):
                    raise HTTPException(403, "model_unavailable")
        provider = self.allowed[model]
        if provider.key != self._keys[model]:
            raise HTTPException(409, "model_binding_changed")
        return provider

    def model_id(self, provider):
        key = (provider or "").partition("/history=")[0]
        return next((m.id for m in self.profiles if m.matches(key)), None)

    def allows_web_first(self, provider):
        return any(m.matches(provider.key) and m.web_first for m in self.profiles)

    def allows_web(self, provider):
        return any(m.public_web and m.matches(provider.key) for m in self.profiles)

    def view(self, store, db, owner, params, epoch, key, workspace, thread_only):
        from .web_access import ThreadView
        return ThreadView(store, db, owner, params, epoch, key, workspace,
                          tuple(getattr(owner, "destinations", self._keys.values())), thread_only)
