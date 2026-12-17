"""Optional, offline search skill for a small snapshot of workspace records.

This reader has no credentials, filesystem discovery, new persistent store or network.
For larger archives implement SearchSkill against the archive's own index instead.
"""

from collections.abc import Iterable, Mapping
import re
from types import MappingProxyType

from .skills import KEY, Record, Scope


class WorkspaceRecords:
    """Bind a server-supplied work log to one owner, workspace and model destination."""

    def __init__(self, *, name: str, description: str, owner: str, workspace: str,
                 destination: str, records: Iterable[Record],
                 links: Mapping[str, Iterable[str]] | None = None):
        self.name, self.description = name, description
        if not owner or not destination:
            raise ValueError("missing_scope")
        self._grant = owner, workspace, destination
        items = {}
        for rec in records:
            if (not isinstance(rec, Record) or not KEY.fullmatch(rec.key)
                    or rec.key in items or (rec.owner, rec.workspace) != self._grant[:2]):
                raise ValueError("invalid_or_unscoped_record")
            items[rec.key] = rec
        edges = {k: tuple(v) for k, v in (links or {}).items()}
        if any(k not in items or not set(v).issubset(items) for k, v in edges.items()):
            raise ValueError("missing_link_target")
        self._records = MappingProxyType(items)
        self._links = MappingProxyType(edges)

    def enabled(self, scope: Scope) -> bool:
        return (scope.owner, scope.workspace, scope.destination) == self._grant

    def search(self, scope: Scope, query: str) -> list[str]:
        if not self.enabled(scope):
            return []
        words = set(re.findall(r"[^\W_]+", query.casefold()))
        ranked = []
        for key, rec in self._records.items():
            text = (rec.title + " " + rec.body).casefold()
            matches = sum(word in text for word in words)
            if matches:
                ranked.append((matches, key))
        ranked.sort(key=lambda pair: -pair[0])
        return [key for _, key in ranked]

    def read(self, scope: Scope, key: str) -> Record | None:
        return self._records.get(key) if self.enabled(scope) else None

    def related(self, scope: Scope, key: str) -> tuple[str, ...]:
        return self._links.get(key, ()) if self.enabled(scope) else ()


class ApprovedFolder(WorkspaceRecords):
    """A small, operator-supplied, read-only folder of pinned UTF-8 text editions.

    No walk, arbitrary paths, user upload directory or model-provided file name.
    Permissions are checked on every access. As for any SearchSkill the host must
    also call invalidate(store, owner) on library or ACL changes to revoke replay.
    """

    def __init__(self, *, folder, permits, entries, **options):
        import os
        from pathlib import Path
        root = Path(folder).absolute()
        if not callable(permits) or not root.is_dir() or root.resolve() != root:
            raise ValueError("invalid_folder")
        self._folder, self._permits = root, permits
        st = os.stat(root)
        self._directory = st.st_dev, st.st_ino
        self._files = {}
        records = []
        for key, filename, title, version, sha in entries:
            if (not KEY.fullmatch(key) or Path(filename).name != filename
                    or Path(filename).suffix.lower() not in {".txt",".md"}
                    or not re.fullmatch("[a-f0-9]{64}",sha) or key in self._files):
                raise ValueError("invalid_folder_entry")
            self._files[key] = filename, sha
            text, ts = self._open(key)
            records.append(Record(key, options["owner"], options["workspace"], title, version, text, ts))
        super().__init__(records=records, **options)

    def _open(self, key):
        import os
        import stat
        import hashlib
        filename, sha = self._files[key]
        parent = os.open(self._folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            st = os.fstat(parent)
            if (st.st_dev, st.st_ino) != self._directory:
                raise PermissionError("folder_changed")
            raw = os.open(filename, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            with os.fdopen(raw, "rb") as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    raise PermissionError("invalid_edition")
                data = f.read(125001)
                if len(data)>125000 or hashlib.sha256(data).hexdigest()!=sha:
                    raise PermissionError("edition_changed")
                return data.decode("utf-8"), int(st.st_mtime)
        finally:
            os.close(parent)

    def enabled(self, scope):
        return super().enabled(scope) and self._permits(scope, None) is True

    def read(self, scope, key):
        record = super().read(scope,key)
        if record is None or self._permits(scope,key) is not True:
            return None
        try:
            if self._open(key) != (record.body,record.updated):
                return None
        except (OSError,ValueError):
            return None
        return record

    def search(self, scope, query):
        return [k for k in super().search(scope,query) if self.read(scope,k)]

    def related(self, scope, key):
        if not self.read(scope,key):
            return ()
        return tuple(k for k in super().related(scope,key) if self.read(scope,k))
