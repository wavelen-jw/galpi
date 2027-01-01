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
            member.size = 4
            tar.addfile(member, BytesIO(b"test"))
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
