"""Immutable objects. Only publish staged writes while holding the metadata lock."""

from contextlib import contextmanager
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

VOLUME_FILE = ".galpi-volume"
VOLUME_KEY = "objects.files.volume"


def mark_volume(folder, identity):
    """Bind a newly provisioned files directory to a non-secret random identifier."""
    with (folder / VOLUME_FILE).open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(identity.encode("ascii"))
        f.flush()
        os.fsync(f.fileno())


def require_volume(folder, identity):
    if folder.is_symlink() or folder.parent.is_symlink():
        raise OSError("object_storage_unavailable")
    if isinstance(identity, os.stat_result):
        # Existing unmarked installations retain their startup directory.
        if not os.path.samestat(folder.stat(), identity):
            raise OSError("object_storage_changed")
        return
    with open(folder / VOLUME_FILE, "rb", opener=_regular) as f:
        if not re.fullmatch("[a-f0-9]{32}", identity) or f.read(33) != identity.encode("ascii"):
            raise OSError("object_storage_changed")


def _regular(name, flags):
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not_regular")
        return fd
    except BaseException:
        os.close(fd)
        raise


def root_for(db):
    entry = db.execute(
        "SELECT value FROM settings WHERE name='objects.path'"
    ).fetchone()
    if entry:
        return Path(entry[0])
    raise RuntimeError("object_storage_unavailable")


def object_path(root, area, key):
    if area not in ("files", "drafts") or not valid_key(key):
        raise ValueError("invalid_object_id")
    return root / area / key


def valid_key(key):
    return isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key) is not None


class InvalidOriginal(OSError):
    pass


def open_verified(path, expected):
    """Return the checked, rewound descriptor. Never open another path after verification."""
    return verified_attachment(path, expected)[0]


def verified_attachment(path, expected, *, inline_limit=-1):
    """Check the exact bytes sent inline, or rewind the pinned file for streaming."""
    if path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise OSError("object_storage_unavailable")
    stream = open(path, "rb", opener=_regular)
    try:
        info = os.fstat(stream.fileno())
        if info.st_size <= inline_limit:
            data = stream.read(info.st_size + 1)
            if len(data) != info.st_size or sha256(data).hexdigest() != expected:
                raise InvalidOriginal("invalid_original")
            return stream, info, data
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise InvalidOriginal("invalid_original")
        stream.seek(0)
        return stream, info, None
    except BaseException:
        stream.close()
        raise


def intact(path, expected):
    try:
        with open_verified(path, expected):
            return True
    except OSError:
        return False


@contextmanager
def staged(path, data):
    """Write and flush before publishing. Rename on the same volume before DB commit."""
    pending = path.parent / ".pending"
    if path.parent.is_symlink() or path.parent.parent.is_symlink() or pending.is_symlink():
        raise OSError("object_storage_unavailable")
    pending.mkdir(exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=pending, prefix="write-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()

            def publish():
                os.replace(tmp, path)
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

            yield publish
        finally:
            tmp.unlink(missing_ok=True)


def draft_bytes(db, content, key):
    raw = object_path(root_for(db), "drafts", key).read_bytes()
    if sha256(raw).hexdigest() != key or len(raw) != content:
        raise ValueError("invalid_draft")
    return raw


def _retire(db, store, area, key):
    """Called only after a committed deletion, under the publication lock."""
    query = ("SELECT 1 FROM sources WHERE hash=? LIMIT 1" if area == "files"
             else "SELECT 1 FROM galpi_desk WHERE sha=? LIMIT 1")
    if not db.execute(query, (key,)).fetchone() and valid_key(key):
        path = object_path(store.objects, area, key)
        # A missing mount is not evidence that the object was deleted. Leave
        # the retirement for the next sweep if the directory is unavailable.
        try:
            if store.objects.is_symlink():
                return False
            if area == "files":
                require_volume(store.file_dir, store.file_volume)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.unlink(key, dir_fd=fd)
            except FileNotFoundError:
                pass
            finally:
                os.close(fd)
        except OSError:
            return False
    db.execute("DELETE FROM retired_objects WHERE area=? AND key=?", (area, key))
    return True


def collect_file(store, key):
    # The deletion trigger leaves a durable retirement even if this web dies
    # before it can run the usual immediate cleanup.
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM retired_objects WHERE area='files' AND key=?", (key,)).fetchone():
            _retire(db, store, "files", key)


def collect(store):
    import time

    for area in ("files", "drafts"):
        if area == "files":
            try:
                require_volume(store.file_dir, store.file_volume)
            except OSError:
                continue
        pending = store.objects / area / ".pending"
        if pending.is_dir() and not any(p.is_symlink() for p in (store.objects, pending.parent, pending)):
            for path in pending.glob("write-*"):
                try:
                    if path.is_file() and time.time() - path.stat().st_mtime > 86400:
                        path.unlink(missing_ok=True)
                except OSError:
                    pass
    with store.db() as db:
        for _ in range(16):
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT area,key FROM retired_objects LIMIT 64"
            ).fetchall()
            removed = sum(_retire(db, store, area, key) for area, key in pending)
            db.commit()
            if not removed or len(pending) < 64:
                return
