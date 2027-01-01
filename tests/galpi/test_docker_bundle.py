"""Offline transfer tests use inert Docker archives and never contact a daemon."""
from io import BytesIO
import json
import tarfile

import pytest

from scripts import galpi_docker_bundle as bundle


APP = "sha256:" + "a" * 64
PROXY = "sha256:" + "b" * 64
REVISION = "c" * 40


def record(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, BytesIO(data))


def save(path, tags=None, annotations=None, image_id=APP):
    with tarfile.open(path, "w") as tar:
        record(tar, "manifest.json", json.dumps([{"RepoTags": tags}]).encode())
        record(tar, "index.json", json.dumps({"manifests": [{"annotations": annotations or {}, "digest": image_id}]}).encode())


@pytest.fixture()
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "ROOT", tmp_path)
    for name, source in bundle.FILES.items():
        path = tmp_path / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test " + name)
    (tmp_path / "deploy/compose/.env").write_text("local-only")
    calls = []

    def docker(action, *args):
        calls.append((action, *args))
        if action == "inspect":
            if args[1] == "{{.Id}}":
                return {"app:qa": APP, "proxy:qa": PROXY}.get(args[-1], args[-1])
            assert args[-1] == APP
            return REVISION
        if action == "save":
            assert args[0] == "--output" and args[-1] in (APP, PROXY)
            save(args[1], image_id=args[-1])
        else:
            assert action in ("ls", "load", "tag")
        return ""

    monkeypatch.setattr(bundle, "docker", docker)
    return calls


def make(tmp_path):
    path = tmp_path / "offline.tar"
    bundle.pack("app:qa", "proxy:qa", REVISION, path)
    return path


def test_transfer(local, tmp_path, capsys):
    source = make(tmp_path)
    sha = bundle.checksum(source)
    assert capsys.readouterr().out == f"SHA256={sha}\n"
    assert b"local-only" not in source.read_bytes()
    local.clear()
    bundle.verify(source, sha)
    assert local == []
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["revision"] == REVISION
    assert manifest["images"] == {"galpi": APP, "galpi-proxy": PROXY}
    dest = tmp_path / "release"
    bundle.verify(source, sha, dest)
    assert {p.name for p in dest.iterdir()} == set(bundle.FILES) | {"manifest.json"}
    assert (dest / "haproxy.cfg").stat().st_mode & 0o777 == 0o644
    assert (dest / "compose.yaml").read_text() == "test compose.yaml"
    assert sum(c[0] == "load" for c in local) == 2
    assert [c for c in local if c[0] == "tag"] == [
        ("tag", APP, "galpi-offline:" + APP[7:]),
        ("tag", PROXY, "galpi-proxy-offline:" + PROXY[7:]),
    ]
    assert capsys.readouterr().out.splitlines() == [
        "GALPI_IMAGE=galpi-offline:" + APP[7:],
        "GALPI_PROXY_IMAGE=galpi-proxy-offline:" + PROXY[7:],
    ]
    with pytest.raises(ValueError, match="destination exists"):
        bundle.verify(source, sha, dest)
    with pytest.raises(ValueError, match="output exists"):
        make(tmp_path)


def test_revision_and_symlink(local, tmp_path):
    with pytest.raises(ValueError, match="revision mismatch"):
        bundle.pack("app:qa", "proxy:qa", "d" * 40, tmp_path / "bad.tar")
    path = tmp_path / "deploy/compose/compose.yaml"
    path.unlink()
    path.symlink_to(".env")
    with pytest.raises(ValueError, match="deployment file"):
        make(tmp_path)
    assert not (tmp_path / "offline.tar").exists()


@pytest.mark.parametrize("problem", ["digest", "content", "escape", "duplicate", "link", "missing"])
def test_fail_before_loading(local, tmp_path, problem):
    source = make(tmp_path)
    local.clear()
    with tarfile.open(source, "r:") as tar:
        files = {member.name: tar.extractfile(member).read() for member in tar}
    if problem == "content":
        files["galpi-proxy.tar"] += b"changed"
    if problem == "missing":
        del files["README.md"]
    with tarfile.open(source, "w") as tar:
        for name, data in files.items():
            record(tar, name, data)
        if problem == "escape":
            record(tar, "../unexpected", b"outside")
        elif problem == "duplicate":
            record(tar, "compose.yaml", b"changed")
        elif problem == "link":
            link = tarfile.TarInfo("README.md")
            link.type = tarfile.SYMTYPE
            link.linkname = "../unexpected"
            tar.addfile(link)
    sha = "0" * 64 if problem == "digest" else bundle.checksum(source)
    with pytest.raises((ValueError, FileExistsError)):
        bundle.verify(source, sha, tmp_path / "release")
    assert local == [] and not (tmp_path / "release").exists()
    assert not (tmp_path / "unexpected").exists()


def test_no_retag_on_conflict(local, tmp_path, monkeypatch):
    source = make(tmp_path)
    local.clear()
    fake = bundle.docker

    def occupied(action, *args):
        if action == "ls" and "proxy" in args[-1]:
            return APP
        return fake(action, *args)

    monkeypatch.setattr(bundle, "docker", occupied)
    with pytest.raises(ValueError, match="another image"):
        bundle.verify(source, bundle.checksum(source), tmp_path / "release")
    assert not any(call[0] in ("load", "tag") for call in local)


def test_no_retag_on_wrong_loaded_id(local, tmp_path, monkeypatch):
    source = make(tmp_path)
    local.clear()
    fake = bundle.docker

    def wrong(action, *args):
        if action == "inspect" and args[-1] == PROXY:
            return APP
        return fake(action, *args)

    monkeypatch.setattr(bundle, "docker", wrong)
    with pytest.raises(ValueError, match="ID mismatch"):
        bundle.verify(source, bundle.checksum(source), tmp_path / "release")
    assert not any(call[0] == "tag" for call in local)


def test_rejects_tagged_docker_and_oci_archives(tmp_path):
    path = tmp_path / "save.tar"
    save(path, tags=["other:running"])
    with pytest.raises(ValueError, match="untagged"):
        bundle.check_untagged(path, APP)
    save(path, annotations={"org.opencontainers.image.ref.name": "other:running"})
    with pytest.raises(ValueError, match="OCI"):
        bundle.check_untagged(path, APP)


def test_reject_different_image_already_present_on_host(tmp_path):
    path = tmp_path / "save.tar"
    save(path, image_id=PROXY)
    with pytest.raises(ValueError, match="archive image ID mismatch"):
        bundle.check_untagged(path, APP)
