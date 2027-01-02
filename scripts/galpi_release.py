"""Prepare Galpi releases and tag only the verified production commit."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


BACKEND = Path("galpi/__init__.py")
PACKAGE = Path("package.json")
LOCK = Path("package-lock.json")
LOG = Path("CHANGELOG.md")
FILES = (BACKEND, PACKAGE, LOCK, LOG)
PROD = Path(".chatnext-preview/galpi-production")
VERSION = r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}"
HEADER = re.compile(rf"^## ({VERSION})$", re.M)
RELEASE_PREFIX = "chore(release): Galpi "


def require(ok, message):
    if not ok:
        raise ValueError(message)


def system_tool(name):
    executable = shutil.which(name, path=os.defpath)
    if not executable:
        raise FileNotFoundError(name)
    return executable


def git(*args):
    return subprocess.check_output([system_tool("git"), *args], text=True).strip()


def clean_main():
    require(git("branch", "--show-current") == "main", "운영 배포는 main에서 준비하세요.")
    require(git("rev-parse", "--is-shallow-repository") == "false", "전체 Git 이력이 필요합니다.")
    require(not git("status", "--porcelain", "--untracked-files=no"),
            "추적 파일의 변경을 먼저 검토하고 커밋하세요.")
    return git("rev-parse", "HEAD")


def python_version(text):
    versions = re.findall(rf'^__version__ = "({VERSION})"$', text, re.M)
    require(len(versions) == 1, "갈피 서버 버전을 확인하세요.")
    return versions[0]


def check():
    version = python_version(BACKEND.read_text())
    package = json.loads(PACKAGE.read_text())
    lock = json.loads(LOCK.read_text())
    headings = HEADER.findall(LOG.read_text())
    require(headings and version == package["version"]
            == lock["version"] == lock["packages"][""]["version"] == headings[0],
            "갈피 Python, package.json, 잠금 파일과 변경 이력의 버전을 확인하세요.")
    require(all(key(a) > key(b) for a, b in zip(headings, headings[1:])),
            "변경 이력을 최신 버전부터 중복 없이 기록하세요.")
    return version


def key(version):
    return tuple(map(int, version.split(".")))


def next_version(base, subjects, bump):
    if bump == "auto":
        if any(re.match(r"^[\w-]+(?:\([^)]+\))?!:", s) for s in subjects):
            bump = "major"
        elif any(re.match(r"^feat(?:\([^)]+\))?:", s) for s in subjects):
            bump = "minor"
        else:
            bump = "patch"
    major, minor, patch = key(base)
    if bump == "major":
        return f"{major+1}.0.0"
    if bump == "minor":
        return f"{major}.{minor+1}.0"
    return f"{major}.{minor}.{patch+1}"


def latest():
    tags = [t[1:] for t in git("tag", "--list", "v*").splitlines()
            if re.fullmatch("v" + VERSION, t)]
    if not tags:
        return None
    previous = max(tags, key=key)
    git("merge-base", "--is-ancestor", f"v{previous}", "HEAD")
    return previous


def prepare(version, base, bump):
    """A failed rollout leaves a reusable candidate, never a second bump."""
    if not base:
        require(version == "2.5.0", "최초 2.5.0 이후에는 기존 v 태그를 먼저 가져오세요.")
        return version
    log = LOG.read_text()
    headings = list(HEADER.finditer(log))
    pending = version != base
    if pending:
        require(len(headings) >= 2 and headings[1][1] == base and key(version) > key(base),
                "직전 배포 태그와 변경 이력이 다릅니다. Git 태그를 확인하세요.")
    entries = git("log", "--first-parent", "--format=%H %s", f"v{base}..HEAD")
    changes = []
    for line in entries.splitlines():
        commit, _, title = line.partition(" ")
        if not title.startswith(RELEASE_PREFIX):
            changes.append((commit[:12], title.replace("`", "’")))
    if not changes:
        require(not entries and not pending, "배포할 변경 커밋을 확인하세요.")
        return version
    target = version if pending else next_version(base, [s for _, s in changes], bump)
    # Use literal text so a commit subject cannot inject Markdown links or HTML.
    notes = [f"- `{sha}` `{title}`" for sha, title in changes]
    history = log[:headings[0].start()] + f"## {target}\n\n" + "\n".join(notes)
    history += "\n\n" + log[headings[1 if pending else 0].start():]
    if pending and history == log:
        return version
    package = json.loads(PACKAGE.read_text())
    lock = json.loads(LOCK.read_text())
    package["version"] = lock["version"] = lock["packages"][""]["version"] = target
    BACKEND.write_text(BACKEND.read_text().replace(
        f'__version__ = "{version}"', f'__version__ = "{target}"'))
    for path, data in ((PACKAGE, package), (LOCK, lock)):
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    LOG.write_text(history)
    check()
    git("commit", "--only", "-m", RELEASE_PREFIX + target, "--", *FILES)
    return target


@contextmanager
def exclusive(path):
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def revision(directory):
    sha = (directory / "revision").read_text().strip()
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "운영 revision을 확인하세요.")
    return sha


def verified_editor(directory, sha, version):
    require(directory == (PROD / "current").resolve(strict=True) and revision(directory) == sha,
            "운영 중인 커밋이 배포 대상과 다릅니다.")
    for name in ("live-checked", "verified"):
        require((directory / name).is_file(), f"운영 검사 완료 기록이 없습니다 ({name}).")
    app = directory / "app"
    require((app / BACKEND).read_bytes() == BACKEND.read_bytes(), "서버의 갈피 버전이 다릅니다.")
    stamp = (app / "dist/onedit.json").read_bytes()
    require(stamp == (app / ".onedit/current/release.json").read_bytes(),
            "온편집 빌드와 선택한 런타임이 다릅니다.")
    manifest = json.loads(stamp)
    editor = manifest["version"]
    if re.fullmatch(VERSION + r"-galpi\.[1-9]\d*", editor):
        pin = json.loads(Path("galpi/onedit/live-kits.json").read_text()).get(editor, {})
        require(all(pin.get(key) and pin[key] == manifest.get(key) for key in ("sdk", "runtime")),
                "온편집 수정본이 등록된 배포 파일과 다릅니다.")
    else:
        require(re.fullmatch(VERSION, editor), "온편집 버전 형식을 확인하세요.")
    guide = (app / "dist/about/index.html").read_text()
    require(f"<span>온AI 베타 {version}</span><span>온편집 {editor}</span>" in guide,
            "안내 페이지와 실제 빌드의 버전이 다릅니다.")
    return editor, sha256(stamp).hexdigest()


def finish(sha, version, push):
    # The production switch uses this lock too. Hold it through verification
    # and tagging, never while launching the switch itself.
    with exclusive(PROD / "deploy.lock"):
        directory = (PROD / "current").resolve(strict=True)
        editor, digest = verified_editor(directory, sha, version)
        subprocess.run([sys.executable, "-I", directory / "check_public.py"], check=True)
        require(clean_main() == sha and verified_editor(directory, sha, version) == (editor, digest),
                "검사 중 배포 대상이 바뀌었습니다.")
        tag = f"v{version}"
        note = f"Galpi {version}\n\nOnedit {editor}\nOnedit manifest SHA-256 {digest}\nCommit {sha}"
        if git("tag", "--list", tag):
            require(git("rev-parse", tag + "^{commit}") == sha
                    and git("cat-file", "-t", tag) == "tag"
                    and git("tag", "--list", tag, "--format=%(contents)") == note,
                    "같은 버전의 기존 태그를 변경할 수 없습니다.")
        else:
            git("tag", "-a", tag, sha, "-m", note)
        print(f"{tag} · {sha} · Onedit {editor}", flush=True)
        if push:
            git("push", "--no-follow-tags", "origin", f"refs/tags/{tag}:refs/tags/{tag}")


def release(args):
    head = clean_main()
    if args.push:
        git("fetch", "--tags", "origin")
    base = latest()
    version = check()
    current = PROD / "current"
    live = revision(current) if current.is_symlink() or current.exists() else None
    if live:
        git("merge-base", "--is-ancestor", live, head)
        if live != head and base != version:
            # Don't reuse a version that already went live but failed its public check.
            require(python_version(git("show", f"{live}:{BACKEND}")) != version,
                    "같은 버전의 운영본에 태그가 없습니다. 배포 커밋에서 finish를 실행하세요.")
    if args.action == "deploy" and live != head:
        require(args.candidate, "서식 및 DB 사전 검사를 위해 --candidate 경로를 지정하세요.")
        work = os.environ.get("GALPI_WORK_DATA", "")
        require(work and Path(work).is_absolute(), "회원 DB 확인에 필요한 GALPI_WORK_DATA 절대 경로를 지정하세요.")
        subprocess.run([".venv/bin/python", "-m", "scripts.check_form_schema", work], check=True)
        subprocess.run([".venv/bin/python", "-m", "scripts.check_connector_schema", work], check=True)
    if args.action != "finish":
        version = prepare(version, base, args.bump)
    sha = clean_main()
    print(f"Galpi {version} · {sha}", flush=True)
    if args.action == "prepare":
        return
    if args.action == "finish":
        require(live == sha, "현재 운영 중인 커밋에서만 finish를 실행할 수 있습니다.")
    if version == base:
        require(git("rev-parse", f"v{base}^{{commit}}") == sha and live == sha,
                "기존 배포 태그가 다른 커밋을 가리킵니다.")
    if args.action == "deploy" and live != sha and args.candidate:
        subprocess.run([".venv/bin/python", "-m", "scripts.release_preflight", args.candidate], check=True)
        require(clean_main() == sha, "검사 중 배포 커밋이 바뀌었습니다.")
    if args.push:
        git("push", "--no-follow-tags", "origin", f"{sha}:refs/heads/main")
    if args.action == "deploy" and live != sha:
        env = dict(os.environ, REV=sha, GALPI_VERSION=version,
                   ROOT=str(Path.cwd()), PROD=str(PROD.resolve()))
        env.pop("BASH_ENV", None)
        env.pop("ENV", None)
        subprocess.run([system_tool("bash"), args.script.resolve(strict=True)], env=env, check=True)
    finish(sha, version, args.push)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "prepare", "deploy", "finish"])
    parser.add_argument("--bump", choices=["auto", "major", "minor", "patch"], default="auto")
    parser.add_argument("--candidate", type=Path, help="조립된 배포 후보 디렉터리")
    parser.add_argument("--script", type=Path, help="운영 전환을 담당하는 서버의 Bash 스크립트")
    parser.add_argument("--push", action="store_true", help="origin/main 및 검증한 태그도 푸시")
    args = parser.parse_args()
    if args.action == "deploy" and (not args.script or not args.script.is_file()):
        parser.error("deploy에는 --script 경로가 필요합니다.")
    if args.action == "check":
        print(f"Galpi {check()}")
        return
    with exclusive(Path(git("rev-parse", "--git-common-dir")) / "galpi-release.lock"):
        release(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Galpi release stopped · {error}")
