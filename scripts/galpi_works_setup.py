"""Private, interactive configuration for the dedicated NAVER WORKS trial.

No secrets in arguments, environment values, terminal output, or the checkout.
"""

import argparse
import fcntl
import getpass
import json
import os
from pathlib import Path
import shlex
import stat
import sys
from tempfile import NamedTemporaryFile
import warnings

from cryptography.fernet import Fernet

from galpi.onedit.assets import Config
from galpi import works_auth

HOST = "https://galpi.localhost:18443"
EDITOR = "https://editor.galpi.localhost:18443"
ENV = "GALPI_COLLECTION_WORKS_FILE"
FILE = "works.json"


def directory():
    return Path.home() / ".config" / "galpi-works-trial"


def private(path, *, folder=False):
    info = path.lstat()
    kind = stat.S_ISDIR if folder else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("private_path_required")


def validate_dest(root):
    # No checkout, even if the selected directory is ignored by Git.
    location = root.resolve()
    if any((p / ".git").is_file() or (p / ".git/HEAD").is_file() for p in (location, *location.parents)):
        raise ValueError("outside_checkout_required")
    private(root, folder=True)


def hidden(label):
    # getpass may otherwise fall back to an echoed stdin prompt.
    with open("/dev/tty", "w", encoding="utf-8") as tty, warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        answer = getpass.getpass(label, stream=tty)
    if not answer.strip() or not answer.isprintable():
        raise ValueError("empty_or_invalid_field")
    return answer


def activate(path, host):
    """Check using the actual service loader, restore the previous path on failure."""
    old = os.environ.get(ENV)
    os.environ[ENV] = str(path.absolute())
    try:
        config = works_auth.settings(host)
        config.unseal("check", config.seal("check", {"check": True}))
        return config
    except Exception:
        if old is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = old
        raise


def save(path, content, host=None):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            if host is not None:
                activate(pending, host)
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def configure(root, host):
    Config(host, EDITOR)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    validate_dest(root)
    dest = root / FILE
    # Serialize simultaneous first-time runs, including creation of the Fernet key.
    lock = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.lexists(dest):
            private(dest)
            activate(dest, host)  # Never overwrite an unreadable file or regenerate a lost key.
            values = json.loads(dest.read_text(encoding="utf-8"))
        else:
            values = dict(key=Fernet.generate_key().decode(), redirect_uri=host + works_auth.CALLBACK)
        values.update(client_id=hidden("Client ID (숨김) "), client_secret=hidden("Client Secret (숨김) "))
        save(dest, json.dumps(values), host)
        activate(dest, host)
        save(root / "activate.sh", f"export {ENV}={shlex.quote(str(dest.absolute()))}\n")
        os.fsync(lock)
    finally:
        os.close(lock)


def status(root, host):
    Config(host, EDITOR)
    validate_dest(root)
    private(root / FILE)
    activate(root / FILE, host)
    return {
        "설정": "준비됨",
        "암호화": "확인",
        "Redirect URL": host + works_auth.CALLBACK,
        "실계정 연결": "미확인",
    }


def main(args=None):
    parser = argparse.ArgumentParser(description="네이버웍스 전용 시험 앱 등록과 로컬 설정 검사")
    parser.add_argument("operation", choices=("configure", "status", "match"))
    parser.add_argument("--directory", type=Path, default=directory())
    parser.add_argument("--origin", default=HOST, help="갈피 회원 웹 HTTPS 주소")
    opts = parser.parse_args(args)
    previous = os.umask(0o077)
    try:
        if opts.operation == "configure":
            configure(opts.directory, opts.origin)
        result = status(opts.directory, opts.origin)
        if opts.operation == "match":
            supplied = hidden("시험 앱 Client ID만 입력하세요 (숨김) ")
            matches = works_auth.settings(opts.origin).client_id == supplied
            print("시험 앱 ID 일치" if matches else "시험 앱 ID 불일치")
            return 0 if matches else 2
    except (Exception, KeyboardInterrupt):
        print(
            "설정 미준비. 실계정은 연결하지 않았습니다. 비공개 경로와 파일 권한, HTTPS 주소, 입력값 및 의존성을 확인하세요.",
            file=sys.stderr,
        )
        return 1
    finally:
        os.umask(previous)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
