"""The optional Link kit is authenticated before any file can enter a build context."""
from hashlib import sha256
from io import BytesIO
import tarfile

import pytest

from scripts import galpi_docker_link as link


def test_unapproved_workspace_never_unpacks(tmp_path):
    (tmp_path / "onedit-link-workspace.tar.gz").write_bytes(b"wrong release")
    with pytest.raises(ValueError, match="server archive mismatch"):
        link.prepare(tmp_path, next(iter(link.LIVE_KITS)), tmp_path)
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("change", ["inventory", "source", None])
def test_pinned_build_input(tmp_path, monkeypatch, change):
    inventory = b'{"example":true}'
    data = BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in {
            "runtime/runtime-files.json": inventory,
            "workspace-server.mjs": b"test" if change != "source" else b"modified",
            "SHA256SUMS": (sha256(b"test").hexdigest() + "  workspace-server.mjs\n").encode(),
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, BytesIO(content))
    payload = data.getvalue()
    (tmp_path / "onedit-link-workspace.tar.gz").write_bytes(payload)
    (tmp_path / "private.json").write_text("excluded")
    monkeypatch.setitem(link.LIVE_KITS, "qa", {
        "server": sha256(payload).hexdigest(),
        "inventory": sha256(inventory).hexdigest() if change != "inventory" else "0" * 64,
    })
    stage = tmp_path / "build"
    stage.mkdir()
    if change == "inventory":
        with pytest.raises(ValueError, match="inventory mismatch"):
            link.prepare(tmp_path, "qa", stage)
    elif change == "source":
        with pytest.raises(link.subprocess.CalledProcessError):
            link.prepare(tmp_path, "qa", stage)
    else:
        link.prepare(tmp_path, "qa", stage)
        assert {p.name for p in stage.iterdir()} == {"workspace", "serve.mjs", "Dockerfile"}
        assert not (stage / "workspace/private.json").exists()
