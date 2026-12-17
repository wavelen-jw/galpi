"""Start a fresh Galpi installation without a historical evaluation bundle."""
import os
from pathlib import Path
import secrets
import sys

from chatnext.preview import archive_key
from chatnext.store import dump

ACCESS_CODE_BYTES = 24


def data_dir():
    root = Path(os.environ["GALPI_HOME"]).expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("GALPI_HOME must be outside the checkout")
    return root


def _new_access():
    archive_code = secrets.token_urlsafe(ACCESS_CODE_BYTES)
    registration_code = secrets.token_urlsafe(ACCESS_CODE_BYTES)
    while secrets.compare_digest(archive_code, registration_code):
        registration_code = secrets.token_urlsafe(ACCESS_CODE_BYTES)
    archive_salt = secrets.token_bytes(16)
    registration_salt = secrets.token_bytes(16)
    config = dump(dict(
        version=2,
        salt=archive_salt.hex(), verifier=archive_key(archive_code, archive_salt).hex(),
        registration_salt=registration_salt.hex(),
        registration_verifier=archive_key(registration_code, registration_salt).hex(),
        signing_key=secrets.token_hex(32),
    ))
    return archive_code, registration_code, config


def initialize():
    archive_code, registration_code, config = _new_access()
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "access.json").write_text(config, encoding="utf-8")
    (root / "empty.json").write_text("[]", encoding="utf-8")
    return archive_code, registration_code


def rotate_access():
    root = data_dir()
    access = root / "access.json"
    if not access.is_file() or root.stat().st_mode & 0o077:
        raise ValueError("Rotate credentials only in a private GALPI_HOME")
    archive_code, registration_code, config = _new_access()
    temporary = root / (".access-" + secrets.token_hex(8) + ".json")
    try:
        temporary.write_text(config, encoding="utf-8")
        temporary.replace(access)
    finally:
        temporary.unlink(missing_ok=True)
    return archive_code, registration_code


def create_site():
    from galpi.core.solar import provider
    from chatnext.runtime import Luna
    from .models import LUNA, SOLAR
    from .website import create_site as site

    root = data_dir()
    if not (root / "access.json").is_file() or root.stat().st_mode & 0o077:
        raise ValueError("Initialize a private GALPI_HOME first")
    if not os.getenv("OPENAI_API_KEY") or not os.getenv("UPSTAGE_API_KEY"):
        raise ValueError("Set OPENAI_API_KEY and UPSTAGE_API_KEY on the server")
    os.environ.update(
        GALPI_PREVIEW_DIR=str(Path(__file__).resolve().parents[1]),
        CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"),
        CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
        CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"),
        CHATNEXT_DATA=str(root / "preview"),
        GALPI_WORK_DATA=str(root / "work"),
    )
    solar = provider(root / "solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=15)
    return site(bindings=[(LUNA, Luna()), (SOLAR, solar)])


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] not in ([], ["--rotate-access"]):
        raise SystemExit("usage: python -m galpi.standalone [--rotate-access]")
    rotating = bool(sys.argv[1:])
    archive_code, registration_code = rotate_access() if rotating else initialize()
    print("갈피 접근 코드 교체 완료" if rotating else "갈피 저장소 초기화 완료")
    print("평가 자료 열람 코드:", archive_code)
    print("회원가입 초대 코드:", registration_code)
