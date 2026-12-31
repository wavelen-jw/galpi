"""Guard the tool selection and HA evidence used in local checks."""
import ast
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import ci_scope, galpi_pg_failover_check as ha, galpi_release


def test_system_git_even_with_empty_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert galpi_release.git("--version").startswith("git version")
    seen = []

    def diff(args, **kwargs):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=b"README.md\0")

    monkeypatch.setattr(subprocess, "run", diff)
    assert ci_scope.docs_only("1" * 40, "2" * 40)
    assert Path(seen[0][0]).is_absolute()
    assert "--no-ext-diff" in seen[0] and "--no-textconv" in seen[0]


def test_missing_system_tools_keep_checks_enabled(monkeypatch):
    monkeypatch.setattr(ci_scope.shutil, "which", lambda *args, **kwargs: None)
    assert not ci_scope.docs_only("1" * 40, "2" * 40)
    with pytest.raises(FileNotFoundError):
        galpi_release.system_tool("bash")


@pytest.mark.parametrize("directory", ["relative", "/usr/bin:relative"])
def test_wrapper_rejects_ambiguous_directory_before_initdb(directory):
    result = subprocess.run(
        [galpi_release.system_tool("bash"), "scripts/isolated_postgres.sh", "true"],
        env={"PATH": os.defpath, "GALPI_TEST_PG_BIN": directory},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode and "absolute_pg_bin_required" in result.stderr


def test_ha_tools_require_absolute_directory(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    monkeypatch.setenv("GALPI_TEST_PG_BIN", "relative")
    with pytest.raises(ValueError, match="absolute_pg_bin_required"):
        ha.control(tmp_path, "start")
    assert not calls
    monkeypatch.setenv("GALPI_TEST_PG_BIN", str(tmp_path))
    ha.control(tmp_path, "start")
    assert Path(calls[0][0]) == tmp_path / "pg_ctl"


def test_optimized_ha_checks_still_reject_missing_evidence():
    module = ast.parse(Path(ha.__file__).read_bytes())
    assert not any(isinstance(node, ast.Assert) for node in ast.walk(module))
    code = """
from scripts.galpi_pg_failover_check import require_evidence
for actual, expected in [(False, True), ('wrong', 'still-live'), (None, 'returned')]:
    try:
        require_evidence(actual, expected, 'mismatch')
    except AssertionError as error:
        if str(error) != 'mismatch':
            raise
    else:
        raise RuntimeError('missing check')
require_evidence('returned', 'returned', 'unexpected')
"""
    subprocess.run([sys.executable, "-O", "-c", code], check=True, timeout=30)


def test_candidate_check_uses_system_shell_without_startup_files(tmp_path, monkeypatch):
    from scripts import release_preflight

    monkeypatch.chdir(tmp_path)
    (tmp_path / "package.json").write_text('{"version":"fixture"}')
    monkeypatch.setenv("BASH_ENV", "ignored")
    monkeypatch.setenv("ENV", "ignored")
    monkeypatch.setattr(release_preflight, "git", lambda *args: "revision")
    monkeypatch.setattr(release_preflight, "verify", lambda *args: "editor")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    release_preflight.preflight(tmp_path)
    (command, options), = calls
    assert command[0] == command[2] == galpi_release.system_tool("bash")
    assert Path(command[0]).is_absolute()
    assert not {"ENV", "BASH_ENV"}.intersection(options["env"])


def test_qa_tools_ignore_relative_search_and_pin_system_utilities(tmp_path, monkeypatch):
    from scripts.qa_tools import qa_tool

    monkeypatch.chdir(tmp_path)
    for name in ("node", "openssl", "bash", "sha256sum"):
        tool = tmp_path / name
        tool.touch(mode=0o700)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "relative"]))
    with pytest.raises(FileNotFoundError):
        qa_tool("node")
    with pytest.raises(ValueError):
        qa_tool("../node")
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(tmp_path)]))
    assert qa_tool("node") == str(tmp_path / "node")
    for name in ("openssl", "bash", "sha256sum"):
        system = Path(qa_tool(name))
        assert system.is_absolute() and system.parent != tmp_path
