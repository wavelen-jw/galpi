from hashlib import sha256
import zipfile

import pytest

from scripts.galpi_docker_release import make_zip, select_kit


def test_kit_follows_approved_version_only(tmp_path):
    pins = {"3.1.7": {}, "3.1.8": {}}
    with pytest.raises(ValueError):
        select_kit(tmp_path, pins)
    sdk = tmp_path / "onedit-ai-host-sdk-3.1.7.tgz"
    sdk.touch()
    assert select_kit(tmp_path, pins) == "3.1.7"
    with pytest.raises(ValueError):
        select_kit(tmp_path, {})
    next_sdk = tmp_path / "onedit-ai-host-sdk-3.1.8.tgz"
    next_sdk.touch()
    with pytest.raises(ValueError):
        select_kit(tmp_path, pins)
    sdk.unlink()
    assert select_kit(tmp_path, pins) == "3.1.8"


def test_zip_receipt_and_member_hashes(tmp_path):
    source = tmp_path / "transfer"
    (source / "evidence").mkdir(parents=True)
    (source / "images.tar").write_bytes(b"images")
    (source / "evidence/version").write_text("3.1.7")
    output = tmp_path / "package.zip"
    assert make_zip(source, output) == sha256(output.read_bytes()).hexdigest()
    with zipfile.ZipFile(output) as archive:
        entries = archive.read("SHA256SUMS").decode().splitlines()
        assert len(entries) == 2
        for line in entries:
            sha, path = line.split("  ")
            assert sha == sha256(archive.read(path)).hexdigest()
    (source / "SHA256SUMS").unlink()
    with pytest.raises(FileExistsError):
        make_zip(source, output)


@pytest.mark.parametrize("name", ["file", "folder"])
def test_do_not_export_symlinks(tmp_path, name):
    source = tmp_path / "transfer"
    source.mkdir()
    (source / "private").symlink_to(tmp_path if name == "folder" else tmp_path / name)
    with pytest.raises(ValueError, match="unsafe"):
        make_zip(source, tmp_path / "package.zip")


def test_archive_windows_keep_zip_contents(tmp_path, monkeypatch):
    from scripts import galpi_docker_bundle as bundle
    if not hasattr(bundle.os, "posix_fadvise"):
        pytest.skip("Linux cache hints")
    calls = []
    monkeypatch.setattr(bundle.ArchiveStream, "WINDOW", 65536)
    monkeypatch.setattr(bundle.os, "posix_fadvise", lambda *args: calls.append(args))
    source = tmp_path / "transfer"
    source.mkdir()
    payload = b"compressed layers" * 200000
    (source / "images.tar").write_bytes(payload)
    out = tmp_path / "test.zip"
    assert make_zip(source, out) == sha256(out.read_bytes()).hexdigest()
    with zipfile.ZipFile(out) as archive:
        assert archive.read("images.tar") == payload
    assert any(start > 0 for _, start, *_ in calls)
