import json

import pytest

from scripts.trivy_compare import ROLES, compare


def snapshot(folder, *items):
    folder.mkdir()
    for name in ROLES:
        deps = name == "deps"
        row = dict(Type="npm" if deps else "debian", Target="package-lock.json" if deps else folder.name,
                   Packages=[{"Name": "demo"}], Vulnerabilities=list(items) if name == "app" else [])
        data = dict(SchemaVersion=2, ArtifactType="filesystem" if deps else "container_image", Results=[row])
        (folder / (name + ".json")).write_text(json.dumps(data))
    return folder


def test_trivy_flags_new_priority_escalation_and_patch(tmp_path):
    issue = dict(Severity="HIGH", InstalledVersion="1", PkgName="demo", VulnerabilityID="a")
    old = snapshot(tmp_path / "old", issue, dict(issue, VulnerabilityID="b"))
    new = snapshot(tmp_path / "new", dict(issue, InstalledVersion="2", Severity="CRITICAL", FixedVersion="3"),
                   dict(issue, VulnerabilityID="c"), dict(issue, VulnerabilityID="d", Severity="LOW"))
    result = compare(old, new)
    assert result["before"] == result["after"] == 2
    assert [v["id"] for v in result["added"]] == ["c"]
    assert [v["id"] for v in result["removed"]] == ["b"]
    for key in ("escalated", "new_fixes", "version_changes"):
        assert [v["id"] for v in result[key]] == ["a"]


def test_trivy_never_treats_missing_scans_as_resolution(tmp_path):
    old, new = snapshot(tmp_path / "old"), snapshot(tmp_path / "new")
    assert not compare(old, new)["added"]
    target = new / "deps.json"
    data = json.loads(target.read_text())
    data["Results"][0]["Type"] = "pip"
    target.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="missing scan targets"):
        compare(old, new)
    data["Results"] = []
    target.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="empty report"):
        compare(old, new)


def test_trivy_exit_codes(tmp_path, monkeypatch):
    import sys
    from scripts.trivy_compare import main

    issue = dict(Severity="CRITICAL", InstalledVersion="1", PkgName="demo", VulnerabilityID="a")
    old, new = snapshot(tmp_path / "old"), snapshot(tmp_path / "new", issue)
    monkeypatch.setattr(sys, "argv", ["compare", str(old), str(new)])
    assert main() == 1
    monkeypatch.setattr(sys, "argv", ["compare", str(new), str(new)])
    assert main() == 0
    (new / "db.json").unlink()
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
