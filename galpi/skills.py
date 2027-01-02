"""Trusted, read-only search extensions. No plugin imports from prompts or user files."""

from dataclasses import dataclass
from itertools import islice
import re
from typing import Iterable, Protocol

from galpi.backend.store import digest, dump

NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
KEY = re.compile(r"[a-zA-Z0-9_-]{1,96}")
BUILTINS = {
    "documents": "files, attachments and their editions",
    "conversations": "user messages and assistant drafts in accessible conversations",
    "memory": "user-confirmed scoped records",
}


@dataclass(frozen=True)
class Scope:
    """Bound by the server. The model never supplies an owner or workspace."""

    owner: str
    workspace: str
    destination: str
    epoch: int
    history: bool
    personal: bool
    shared_space: tuple[str, str] | None = None


@dataclass(frozen=True)
class Record:
    """One independently citable source passage. Keys are opaque, never URLs or credentials."""

    key: str
    owner: str
    workspace: str
    title: str
    version: str
    body: str
    updated: int

    def metadata(self):
        return dict(title=self.title, version=self.version, updated=self.updated)

    @property
    def fingerprint(self):
        return digest(dump([self.key, self.metadata(), self.body]).encode())


class SearchSkill(Protocol):
    """Server-installed readers. Recheck grants on read, including the destination.

    Readers must not write to the source or forward queries outside their bound
    endpoint. Revoke via invalidate() on ACL changes.
    """

    name: str
    description: str

    def enabled(self, scope: Scope) -> bool: ...
    def search(self, scope: Scope, query: str) -> Iterable[str | Record]: ...
    def read(self, scope: Scope, key: str) -> Record | None: ...
    def related(self, scope: Scope, key: str) -> Iterable[str]: ...


def registered(skills: Iterable[SearchSkill]) -> tuple[SearchSkill, ...]:
    entries = tuple(skills)
    seen = {*BUILTINS, "outline", "all", "web"}
    for skill in entries:
        name = getattr(skill, "name", None)
        desc = getattr(skill, "description", None)
        if (not isinstance(name, str) or not NAME.fullmatch(name) or name in seen
                or not isinstance(desc, str) or not (1 <= len(desc.strip()) <= 180)
                or not all(callable(getattr(skill, op, None))
                           for op in ("enabled", "search", "read", "related"))):
            raise ValueError("invalid_or_duplicate_search_skill")
        seen.add(name)
    return entries


def active(skills, scope):
    visible = {}
    for skill in skills:
        try:
            if skill.enabled(scope) is True:
                visible[skill.name] = skill
        except (OSError, ValueError, RuntimeError):
            continue  # A disconnected source cannot make a normal chat unavailable.
    return visible


def invalidate(store, owner):
    """A connector changing access uses the existing revocation path, including replay."""
    with store.db() as db:
        db.execute("begin immediate")
        store.invalidate(db, owner)


def resolve(skills, scope, source):
    """Resolve the same immutable passage, not today's record at a stale address."""
    parts = source.split(".")
    if len(parts) != 4 or parts[0] != "G" or not KEY.fullmatch(parts[2]):
        raise ValueError("invalid_skill_address")
    _, name, key, fingerprint = parts
    skill = skills.get(name)
    if not skill or skill.enabled(scope) is not True:
        raise PermissionError("skill_inactive")
    if (connection := getattr(skill, "connection_id", None)) and not fingerprint.startswith(connection + ":"):
        raise PermissionError("changed_or_unavailable_record")
    entry = allowed_record(skill, scope, key)
    if entry is None or record_fingerprint(skill, entry) != fingerprint:
        raise PermissionError("changed_or_unavailable_record")
    return skill, entry


def record_fingerprint(skill, entry):
    connection = getattr(skill, "connection_id", None)
    return f"{connection}:{entry.fingerprint}" if connection else entry.fingerprint


def allowed_record(skill, scope, key):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError("invalid_record_key")
    return _checked(scope, key, skill.read(scope, key))


def _checked(scope, key, entry):
    if not isinstance(entry, Record) or (entry.owner, entry.workspace) != (scope.owner, scope.workspace):
        return None
    if (entry.key != key or not all(isinstance(v, str) and v.strip()
                                    for v in (entry.version, entry.body, entry.title))
            or len(entry.title) > 200 or len(entry.version) > 120 or type(entry.updated) is not int):
        raise ValueError("invalid_record")
    return entry


def collect(skill, scope, keys, check):
    """Deduplicate within this skill only. Readers return a ranked stream of passage keys."""
    seen = set()
    for hit in islice(keys, 64):
        if check:
            check()
        key = hit.key if isinstance(hit, Record) else hit
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("invalid_record_key")
        if key in seen:
            continue
        seen.add(key)
        record = _checked(scope, key, hit) if isinstance(hit, Record) else allowed_record(skill, scope, key)
        if record is not None:
            yield record
