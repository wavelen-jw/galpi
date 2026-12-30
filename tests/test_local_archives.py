"""Local workspace and revision archives are unpacked in disposable directories."""
from io import BytesIO
import tarfile

import pytest

from scripts import stage_onedit
from tests.galpi import ha_latency


def archive(*records, compressed=True):
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz" if compressed else "w") as tar:
        for name, kind, mode, blob in records:
            entry = tarfile.TarInfo(name)
            entry.type = kind
            entry.mode = mode
            entry.size = len(blob)
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                entry.linkname = "readme"
            tar.addfile(entry, BytesIO(blob))
    return stream.getvalue()


def test_workspace_tree_preserves_bytes_and_owner_execution(tmp_path):
    data = archive(
        (".", tarfile.DIRTYPE, 0o755, b""),
        ("./empty", tarfile.DIRTYPE, 0o775, b""),
        ("./app/start.sh", tarfile.REGTYPE, 0o755, b"fixture"),
        ("./app/metadata.json", tarfile.REGTYPE, 0o644, b"{}"),
    )
    dest = tmp_path / "workspace"
    stage_onedit.unpack_local_tree(data, dest)
    assert (dest / "empty").is_dir()
    assert (dest / "app/start.sh").read_bytes() == b"fixture"
    assert (dest / "app/start.sh").stat().st_mode & 0o7777 == 0o700
    assert (dest / "app/metadata.json").stat().st_mode & 0o7777 == 0o600


def test_workspace_archive_reads_only_a_bounded_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(stage_onedit, "MIB", 1)
    path = tmp_path / "kit.tar.gz"
    path.write_bytes(bytes(96))
    payload = stage_onedit.read_workspace_archive(path)
    for size in (97, 0):
        path.write_bytes(bytes(size))
        with pytest.raises(ValueError, match="size limit"):
            stage_onedit.read_workspace_archive(path)
    assert payload == bytes(96)


def test_ha_revision_uses_uncompressed_tree(tmp_path, monkeypatch):
    data = archive(("galpi/README.md", tarfile.REGTYPE, 0o664, b"fixture"), compressed=False)
    monkeypatch.setattr(ha_latency.subprocess, "check_output", lambda *a, **kw: data)
    result = ha_latency.product(tmp_path, "abcdef1", screens=False)
    assert result == tmp_path / "version"
    assert (result / "galpi/README.md").read_bytes() == b"fixture"


@pytest.mark.parametrize("name, kind", [
    ("./readme", tarfile.REGTYPE),
    ("./docs/../copy", tarfile.REGTYPE),
    ("./copy", tarfile.SYMTYPE),
    ("./copy", tarfile.LNKTYPE),
    ("./pipe", tarfile.FIFOTYPE),
])
def test_invalid_revision_leaves_no_partial_install(tmp_path, monkeypatch, name, kind):
    payload = archive(
        ("readme", tarfile.REGTYPE, 0o644, b"one"),
        (name, kind, 0o644, b""),
        compressed=False,
    )
    monkeypatch.setattr(ha_latency.subprocess, "check_output", lambda *a, **kw: payload)
    with pytest.raises(ValueError):
        ha_latency.product(tmp_path, "abcdef1", screens=False)
    assert not list(tmp_path.iterdir())


def test_tree_never_merges_with_existing_destination(tmp_path):
    existing = tmp_path / "existing"
    existing.mkdir()
    link = tmp_path / "workspace"
    link.symlink_to(existing, target_is_directory=True)
    data = archive(("file", tarfile.REGTYPE, 0o600, b"fixture"))
    for dest in (existing, link):
        with pytest.raises(ValueError):
            stage_onedit.unpack_local_tree(data, dest)
    assert link.is_symlink()
    assert not list(existing.iterdir())


def test_tree_size_budget_applies_to_all_files(tmp_path, monkeypatch):
    monkeypatch.setattr(stage_onedit, "MIB", 1)
    data = archive(
        ("one", tarfile.REGTYPE, 0o644, bytes(100)),
        ("two", tarfile.REGTYPE, 0o644, bytes(100)),
    )
    with pytest.raises(ValueError):
        stage_onedit.unpack_local_tree(data, tmp_path / "workspace")
    assert not list(tmp_path.iterdir())
