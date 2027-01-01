"""Offline transfer tests use inert Docker archives and never contact a daemon."""
from io import BytesIO
import json
import sys
import tarfile

import pytest

from scripts import galpi_docker_bundle as bundle


APP = "sha256:" + "a" * 64
PROXY = "sha256:" + "b" * 64
DB = "sha256:" + "d" * 64
LINK = "sha256:" + "e" * 64
LOCAL_IMAGES = {"app:qa": APP, "proxy:qa": PROXY, "db:qa": DB, "link:qa": LINK}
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
    for name, source in bundle.ALL_FILES.items():
        path = tmp_path / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test " + name)
    (tmp_path / "deploy/compose/.env").write_text("local-only")
    calls = []

    def docker(action, *args):
        calls.append((action, *args))
        if action == "inspect":
            if args[1] == "{{.Id}}":
                return LOCAL_IMAGES.get(args[-1], args[-1])
            assert args[-1] == APP
            return REVISION
        if action == "save":
            assert args[0] == "--output" and args[-1] in LOCAL_IMAGES.values()
            save(args[1], image_id=args[-1])
        else:
            assert action in ("ls", "load", "tag")
        return ""

    monkeypatch.setattr(bundle, "docker", docker)
    return calls


def make(tmp_path, **profiles):
    path = tmp_path / "offline.tar"
    bundle.pack("app:qa", "proxy:qa", REVISION, path, **profiles)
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
    assert set(manifest) == {"format", "revision", "images", "sha256"}
    assert manifest["format"] == "galpi-docker-v1"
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


@pytest.mark.parametrize("profiles", [
    ["db"], ["link"], ["documents"], ["db", "link"], ["db", "documents"],
    ["documents", "link"], ["db", "documents", "link"],
])
def test_profile_cli(local, tmp_path, capsys, monkeypatch, profiles):
    source = tmp_path / "offline.tar"
    files = set(bundle.FILES)
    images = {"galpi": APP, "galpi-proxy": PROXY}
    args = ["bundle", "pack", "--image", "app:qa", "--proxy-image", "proxy:qa", "--revision",
            REVISION, "--output", str(source)]
    if "db" in profiles:
        args.extend(["--db-image", "db:qa"])
        files.update({"db.yaml", "DB.md", "galpi_docker_db.py"})
        images["galpi-db"] = DB
    if "link" in profiles:
        args.extend(["--link-image", "link:qa"])
        files.update({"link.yaml", "link-web.py", "link.md"})
        images["galpi-link"] = LINK
    if "documents" in profiles:
        args.append("--documents")
        files.update({"document-embed.yaml", "document-ocr.yaml", "document-report.yaml",
                      "document.md", "galpi_docker_document.py", "ocr-models.sha256"})
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(bundle.os, "umask", lambda mode: None)
    bundle.main()
    sha = bundle.checksum(source)
    assert capsys.readouterr().out == f"SHA256={sha}\n"
    assert b"local-only" not in source.read_bytes()
    local.clear()
    bundle.verify(source, sha)
    assert local == []
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["profiles"] == profiles
    assert manifest["images"] == images
    assert set(manifest["sha256"]) == files | {name + ".tar" for name in images}
    dest = tmp_path / "release"
    bundle.verify(source, sha, dest)
    assert {p.name for p in dest.iterdir()} == files | {"manifest.json"}
    for name in files:
        mode = 0o644 if name in {"haproxy.cfg", "link-web.py", "ocr-models.sha256"} else 0o600
        assert (dest / name).stat().st_mode & 0o777 == mode
        assert (dest / name).read_text() == "test " + name
    assert sum(c[0] == "load" for c in local) == len(images)
    assert capsys.readouterr().out.splitlines() == [
        ("GALPI_IMAGE" if name == "galpi" else name.upper().replace("-", "_") + "_IMAGE")
        + "=" + name + "-offline:" + image_id[7:] for name, image_id in images.items()
    ]


@pytest.mark.parametrize("problem", [
    "unknown", "duplicate", "extra_field", "duplicate_field", "undeclared", "missing",
    "no_image", "extra_image", "wrong_image", "unlisted_file", "changed_file",
])
def test_bad_profile_rejected_before_docker(local, tmp_path, problem):
    source = make(tmp_path, link_image="link:qa", documents=True)
    local.clear()
    with tarfile.open(source, "r:") as tar:
        files = {member.name: tar.extractfile(member).read() for member in tar}
    manifest = json.loads(files.pop("manifest.json"))
    if problem == "unknown":
        manifest["profiles"].append("other")
    elif problem == "duplicate":
        manifest["profiles"].append("link")
    elif problem == "extra_field":
        manifest["custom"] = {}
    elif problem == "undeclared":
        manifest["profiles"].remove("documents")
    elif problem == "missing":
        del files["link-web.py"], manifest["sha256"]["link-web.py"]
    elif problem == "no_image":
        del manifest["images"]["galpi-link"]
    elif problem == "extra_image":
        manifest["images"]["galpi-db"] = DB
    elif problem == "wrong_image":
        manifest["images"]["galpi-link"] = APP
    elif problem == "unlisted_file":
        del manifest["sha256"]["document-report.yaml"]
    elif problem == "changed_file":
        files["link-web.py"] += b"changed"
    data = json.dumps(manifest).encode()
    if problem == "duplicate_field":
        data = b'{"profiles": [],' + data[1:]
    with tarfile.open(source, "w") as tar:
        record(tar, "manifest.json", data)
        for name, data in files.items():
            record(tar, name, data)
    for dest in (None, tmp_path / "release"):
        with pytest.raises(ValueError):
            bundle.verify(source, bundle.checksum(source), dest)
    assert local == [] and not (tmp_path / "release").exists()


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


def test_verify_reads_in_place(local, tmp_path, monkeypatch, capsys):
    source = make(tmp_path)
    local.clear()
    capsys.readouterr()
    monkeypatch.setattr(bundle.tempfile, "TemporaryDirectory",
                        lambda *a, **kw: pytest.fail("verify should not unpack files"))
    bundle.verify(source, bundle.checksum(source))
    assert json.loads(capsys.readouterr().out)["images"]["galpi"] == APP
    assert local == []


def test_checkout_bind_permissions(tmp_path, monkeypatch):
    from scripts import galpi_docker_check as check
    source = tmp_path / "deploy/compose"
    source.mkdir(parents=True)
    for name in ("compose.yaml", "db.yaml", "link.yaml", "haproxy.cfg", "link-web.py"):
        (source / name).write_text(name)
        (source / name).chmod(0o600)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    stage = tmp_path / "stage"
    stage.mkdir()
    assert check.checkout_config(stage) == stage / "compose.yaml"
    for name in ("haproxy.cfg", "link-web.py"):
        assert (stage / name).read_text() == name
        assert (stage / name).stat().st_mode & 0o777 == 0o644
        assert (source / name).stat().st_mode & 0o777 == 0o600
