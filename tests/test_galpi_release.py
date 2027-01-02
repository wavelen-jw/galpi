"""Exercise the release CLI with a disposable main branch, origin and web host."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/galpi_release.py"
BASE = "2.5.0"  # Bootstrap release, including when these tests run on later versions.
DEPLOY = r"""
set -eu
test "$PROD" = "$PWD/.chatnext-preview/galpi-production"
test "$REV" = "$(git rev-parse HEAD)"
test "${#REV}" = 40
dir="$PWD/.chatnext-preview/host-$REV"
mkdir -p "$PROD" "$dir/app/galpi" "$dir/app/dist/about" "$dir/app/.onedit/current"
cp galpi/__init__.py "$dir/app/galpi/"
printf '%s\n' "$REV" > "$dir/revision"
touch "$dir/verified" "$dir/live-checked"
printf '{"version":"2.1.10"}\n' > "$dir/app/dist/onedit.json"
cp "$dir/app/dist/onedit.json" "$dir/app/.onedit/current/release.json"
echo "<div><span>온AI 베타 $GALPI_VERSION</span><span>온편집 2.1.10</span></div>" > "$dir/app/dist/about/index.html"
echo 'raise SystemExit(0)' > "$dir/check_public.py"
ln -sfn "$dir" "$PROD/current"
"""


def run(*args, success=True):
    result = subprocess.run(args, check=False, capture_output=True, text=True, timeout=30,
                            env={"PATH": os.environ["PATH"], "HOME": str(Path.cwd().parent),
                                 "GALPI_WORK_DATA": str(Path.cwd().parent / "work"),
                                 "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
                                 "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"})
    assert (result.returncode == 0) == success, (args, result.stdout, result.stderr)
    return result.stdout.strip()


def git(*args):
    return run("git", *args)


def release(*args, **kwargs):
    if args[0] == "deploy":
        args += ("--candidate", str(Path.cwd().parent / "candidate"))
    return run(sys.executable, CLI, *args, **kwargs)


@pytest.fixture
def deploy(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    git("init", "-b", "main")
    git("config", "user.name", "Galpi test")
    git("config", "user.email", "galpi@example.invalid")
    Path("galpi").mkdir()
    current = json.loads((ROOT / "package.json").read_text())["version"]
    Path("galpi/__init__.py").write_text((ROOT / "galpi/__init__.py").read_text().replace(
        f'__version__ = "{current}"', f'__version__ = "{BASE}"'))
    for name in ("package.json", "package-lock.json"):
        package = json.loads((ROOT / name).read_text())
        package["version"] = BASE
        if name == "package-lock.json":
            package["packages"][""]["version"] = BASE
        Path(name).write_text(json.dumps(package, indent=2) + "\n")
    log = (ROOT / "CHANGELOG.md").read_text()
    Path("CHANGELOG.md").write_text(log[:log.index("## ")] + log[log.index("## " + BASE):])
    Path(".gitignore").write_text(".chatnext-preview/\n.venv/\n__pycache__/\n")
    Path(".venv/bin").mkdir(parents=True)
    Path(".venv/bin/python").symlink_to(sys.executable)
    Path("scripts").mkdir()
    Path("scripts/__init__.py").touch()
    for module in ("check_form_schema", "check_connector_schema", "release_preflight"):
        target = "candidate" if module == "release_preflight" else "work"
        Path(f"scripts/{module}.py").write_text(
            "import sys\nfrom pathlib import Path\n"
            f"assert Path(sys.argv[1]) == Path.cwd().parent / '{target}'\n"
            f"assert not (Path.cwd().parent / '{module}.blocked').exists()\n"
        )
    git("add", ".")
    git("commit", "-m", "Initial release")
    script = tmp_path / "deploy.sh"
    script.write_text(DEPLOY)
    return script


def change(message):
    Path("feature.txt").write_text(message)
    git("add", "feature.txt")
    git("commit", "-m", message)


def assert_released(version):
    tag = "v" + version
    assert git("cat-file", "-t", tag) == "tag"
    assert git("rev-parse", tag + "^{}") == git("rev-parse", "HEAD")
    assert "2.1.10" in git("tag", "-l", tag, "--format=%(contents)")
    assert f'__version__ = "{version}"' in Path("galpi/__init__.py").read_text()
    assert json.loads(Path("package.json").read_text())["version"] == version
    lock = json.loads(Path("package-lock.json").read_text())
    assert lock["version"] == lock["packages"][""]["version"] == version
    assert Path("CHANGELOG.md").read_text().count("## " + version + "\n") == 1
    assert git("status", "--porcelain") == ""


def test_automatic_versions_and_repeat_deployment(deploy):
    release("check")
    release("deploy", "--script", deploy)
    assert_released(BASE)
    for message, version in (
        ("fix: retain submitted forms", "2.5.1"),
        ("feat: include tables", "2.6.0"),
        ("feat!: change workspace contract", "3.0.0"),
    ):
        change(message)
        release("deploy", "--script", deploy, "--bump", "auto")
        assert_released(version)
        assert Path("CHANGELOG.md").read_text().count(message) == 1
    before = git("show-ref")
    release("deploy", "--script", deploy)
    assert git("show-ref") == before


def test_failed_public_check_leaves_prepared_commit_for_retry(deploy):
    release("deploy", "--script", deploy)
    change("fix: preserve the original")
    release("prepare", "--bump", "minor")
    head = git("rev-parse", "HEAD")
    tag = git("tag")
    deploy.write_text(DEPLOY.replace("SystemExit(0)", "SystemExit(1)"))
    release("deploy", "--script", deploy, success=False)
    assert git("tag") == tag
    checker = Path(".chatnext-preview/galpi-production/current/check_public.py")
    checker.write_text("raise SystemExit(0)\n")
    release("finish")
    assert git("rev-parse", "HEAD") == head
    assert_released("2.6.0")


def test_failed_switch_reuses_the_prepared_version(deploy):
    release("deploy", "--script", deploy)
    change("fix: handle resubmission")
    deploy.write_text("exit 1\n")
    release("deploy", "--script", deploy, success=False)
    prepared = git("rev-parse", "HEAD")
    assert git("tag") == "v2.5.0"
    deploy.write_text(DEPLOY)
    release("deploy", "--script", deploy)
    assert git("rev-parse", "HEAD") == prepared
    assert_released("2.5.1")


def test_existing_release_cannot_be_retagged_for_another_editor(deploy):
    release("deploy", "--script", deploy)
    original = git("rev-parse", "v2.5.0")
    app = Path(".chatnext-preview/galpi-production/current/app")
    for name in ("dist/onedit.json", ".onedit/current/release.json", "dist/about/index.html"):
        path = app / name
        path.write_text(path.read_text().replace("2.1.10", "2.1.11"))
    release("finish", success=False)
    assert git("rev-parse", "v2.5.0") == original


@pytest.mark.parametrize("broken", [
    'echo "stale" > "$dir/revision"',
    'echo \'{"version":"1.0.0"}\' > "$dir/app/dist/onedit.json"',
    'echo "old" > "$dir/app/dist/about/index.html"',
    'mv "$dir/live-checked" "$dir/incomplete"',
])
def test_tag_requires_verified_matching_deployment(deploy, broken):
    release("prepare")
    release("finish", success=False)
    deploy.write_text(DEPLOY + broken + "\n")
    release("deploy", "--script", deploy, success=False)
    assert git("tag") == ""


def test_dirty_sources_are_preserved(deploy):
    source = Path("galpi/__init__.py")
    content = source.read_text() + "\n# pending work\n"
    source.write_text(content)
    head = git("rev-parse", "HEAD")
    release("deploy", "--script", deploy, success=False)
    assert git("rev-parse", "HEAD") == head
    assert source.read_text() == content
    assert not Path(".chatnext-preview/galpi-production/current").exists()


def test_version_drift_is_rejected(deploy):
    lock = Path("package-lock.json")
    package = json.loads(lock.read_text())
    package["packages"][""]["version"] = "0.0.1"
    lock.write_text(json.dumps(package))
    release("check", success=False)


def test_push_uses_local_bare_origin_only(deploy, tmp_path):
    origin = tmp_path / "origin.git"
    git("init", "--bare", "-b", "main", origin)
    git("remote", "add", "origin", origin)
    git("push", "-u", "origin", "main")
    release("deploy", "--script", deploy, "--push")
    assert_released(BASE)
    change("feat(files): new folder")
    release("deploy", "--script", deploy, "--push")
    assert_released("2.6.0")
    assert git("show-ref", "--heads", "--tags") == git("--git-dir", origin, "show-ref")


@pytest.mark.parametrize("runtime", ["matching", "unexpected"])
def test_pinned_editor_patch(deploy, runtime):
    editor = "2.1.10-galpi.1"
    pins = Path("galpi/onedit/live-kits.json")
    pins.parent.mkdir()
    pins.write_text(json.dumps({editor: {"sdk": "sdk", "runtime": "matching"}}))
    git("add", str(pins))
    git("commit", "-m", "Register editor patch")
    stamp = json.dumps({"version": editor, "sdk": "sdk", "runtime": runtime})
    deploy.write_text(DEPLOY.replace('{"version":"2.1.10"}', stamp).replace("2.1.10<", editor + "<"))
    release("deploy", "--script", deploy, success=runtime == "matching")
    if runtime == "matching":
        assert_released(BASE)
    else:
        assert not git("tag", "--list")


def test_forms_require_assembled_candidate_before_switch(deploy):
    run(sys.executable, CLI, "deploy", "--script", deploy, success=False)
    assert not Path(".chatnext-preview/galpi-production/current").exists()


@pytest.mark.parametrize("module", ["check_form_schema", "check_connector_schema", "release_preflight"])
def test_failed_check_prevents_switch(deploy, module):
    (deploy.parent / f"{module}.blocked").touch()
    release("deploy", "--script", deploy, success=False)
    assert not git("tag")
    assert not Path(".chatnext-preview/galpi-production/current").exists()
