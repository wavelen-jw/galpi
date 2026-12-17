"""Start a fresh Galpi installation without a historical evaluation bundle."""
import os
from getpass import getpass
from pathlib import Path
import secrets

from galpi.backend.preview import archive_key
from galpi.backend.store import dump


def data_dir():
    root = Path(os.environ["GALPI_HOME"]).expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("GALPI_HOME must be outside the checkout")
    return root


def initialize(code):
    if not code or code != code.strip() or len(code.encode("utf-16-le")) > 256 or "\n" in code or "\r" in code:
        raise ValueError("Invalid registration code")
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    salt = secrets.token_bytes(16)
    (root / "access.json").write_text(dump(dict(
        salt=salt.hex(), verifier=archive_key(code, salt).hex(), signing_key=secrets.token_hex(32)
    )), encoding="utf-8")
    (root / "empty.json").write_text("[]", encoding="utf-8")


def create_site():
    from galpi.core.solar import provider
    from galpi.backend.runtime import Luna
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
    initialize(getpass("새 설치용 회원가입 코드 입력 (1~128자): "))
    print("갈피 저장소 초기화 완료")
