"""Quiescence, identity, and integrity gates for offline physical recovery."""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
import tarfile

import pytest

from scripts import galpi_docker_db as db

IMAGE_ID = "sha256:" + "a" * 64


def archive(path, kind, extra=None):
    with tarfile.open(path, "w:") as tar:
        for relative in sorted(db.REQUIRED[kind]):
            member = tarfile.TarInfo("./" + relative)
            data = b"a" * 32 if relative.endswith(".galpi-volume") else b"test"
            member.size = len(data)
            tar.addfile(member, BytesIO(data))
        if extra:
            tar.addfile(extra)
    return sha256(path.read_bytes()).hexdigest()


def make(tmp_path, extra=None):
    hashes = {k: archive(tmp_path / f"{k}.tar", k, extra if k == "data" else None)
              for k in ("db", "data", "link")}
    data = json.dumps(dict(format=db.FORMAT, image=IMAGE_ID, sha256=hashes)).encode()
    (tmp_path / "manifest.json").write_bytes(data)
    return sha256(data).hexdigest()


def test_verify(tmp_path):
    checksum = make(tmp_path)
    with ExitStack() as stack:
        image, streams = db.verified(stack, tmp_path, checksum)
        assert image == IMAGE_ID
        assert set(streams) == {"db", "data", "link"}
        assert all(stream.tell() == 0 for stream in streams.values())


@pytest.mark.parametrize("problem", ["manifest", "tamper", "omit", "symlink", "escape", "duplicate"])
def test_refuse_before_contacting_docker(tmp_path, monkeypatch, problem):
    extra = None
    if problem in ("symlink", "escape", "duplicate"):
        extra = tarfile.TarInfo({"escape": "../file", "symlink": "folder",
                                 "duplicate": "galpi/access.json"}[problem])
        if problem == "symlink":
            extra.type = tarfile.SYMTYPE
            extra.linkname = "../other"
    digest = make(tmp_path, extra)
    if problem == "manifest":
        digest = "0" * 64
    if problem == "tamper":
        (tmp_path / "data.tar").write_bytes(b"corrupt")
    volumes = db.volume_names("db", "data", None if problem == "omit" else "link")
    monkeypatch.setattr(db, "docker", lambda *a, **k: pytest.fail("called Docker"))
    with pytest.raises(ValueError):
        db.restore("image", volumes, tmp_path, digest)


@pytest.mark.parametrize("problem", ["image", "existing"])
def test_no_unapproved_creation(tmp_path, monkeypatch, problem):
    digest = make(tmp_path)
    monkeypatch.setattr(db, "engine", lambda image: "other" if problem == "image" else IMAGE_ID)

    def docker(*args):
        assert args == ("volume", "ls", "--quiet")
        return "different\nlink"

    monkeypatch.setattr(db, "docker", docker)
    with pytest.raises(ValueError, match="original database image|unused names"):
        db.restore("image", db.volume_names("db", "data", "link"), tmp_path, digest)


def test_quiescence_and_local_volume_only(monkeypatch):
    info = dict(Name="files", Driver="local", Options=None)
    monkeypatch.setattr(db, "docker", lambda *a: json.dumps([info]) if a[0] == "volume" else "active")
    with pytest.raises(ValueError, match="detach"):
        db.detached("files")
    info["Options"] = {"type": "nfs"}
    with pytest.raises(ValueError, match="plain local"):
        db.detached("files")
    with pytest.raises(ValueError):
        db.volume_names("data", "data", None)
    with pytest.raises(ValueError):
        db.volume_names("db", "/absolute/path", None)


@pytest.mark.parametrize("corrupt", [False, True])
def test_file_bytes_match_object_name_before_restore(tmp_path, corrupt):
    name = "galpi/work/files/" + sha256(b"original").hexdigest()
    path = tmp_path / "data.tar"
    archive(path, "data")
    with tarfile.open(path, "a") as tar:
        member = tarfile.TarInfo(name)
        member.size = 8
        tar.addfile(member, BytesIO(b"modified" if corrupt else b"original"))
    with path.open("rb") as stream:
        if corrupt:
            with pytest.raises(ValueError, match="damaged attachment"):
                db.inspect_archive(stream, "data")
        else:
            assert db.inspect_archive(stream, "data") == sha256(path.read_bytes()).hexdigest()


def test_legacy_checksum_warning_is_sanitized(monkeypatch, capsys):
    result = db.subprocess.CompletedProcess([], 0, b"", b"private\nWARNING: PostgreSQL page checksums disabled\n")
    monkeypatch.setattr(db.subprocess, "run", lambda *args, **kw: result)
    db.helper("image", "volume", "/bin/sh", "-ec", db.STOPPED)
    assert capsys.readouterr().err == "WARNING: PostgreSQL page checksums disabled\n"


def test_invalid_marker_before_restore(tmp_path):
    path = tmp_path / "data.tar"
    archive(path, "data")
    path.write_bytes(path.read_bytes().replace(b"a" * 32, b"x" * 32))
    with path.open("rb") as stream, pytest.raises(ValueError, match="invalid volume marker"):
        db.inspect_archive(stream, "data")
