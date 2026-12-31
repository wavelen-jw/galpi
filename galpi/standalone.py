"""Start a fresh Galpi installation without a historical evaluation bundle."""
import os
import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile

from galpi.backend.preview import new_access_codes
from galpi.backend.store import dump


def data_dir():
    root = Path(os.environ["GALPI_HOME"]).expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("GALPI_HOME must be outside the checkout")
    return root


def initialize():
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    config, codes = new_access_codes()
    fd = os.open(root / "access.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as target:
        target.write(dump(config))
    (root / "empty.json").write_text("[]", encoding="utf-8")
    return codes


def rotate_access(path):
    """Replace only the verifier file and revoke old archive cookies."""
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Expected an existing access configuration file")
    config, codes = new_access_codes()
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as target:
        pending = Path(target.name)
        try:
            target.write(dump(config))
            target.flush()
            os.fsync(target.fileno())
            target.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
    return codes


def create_site():
    from galpi.core.solar import production_provider
    from galpi.core.inkling import optional as inkling
    from galpi.backend.runtime import Luna
    from .models import LUNA, SOLAR
    from .website import create_site as site

    root = data_dir()
    if not (root / "access.json").is_file() or root.stat().st_mode & 0o077:
        raise ValueError("Initialize a private GALPI_HOME first")
    from .closed_env import enabled
    closed = enabled()
    if not closed and (not os.getenv("OPENAI_API_KEY") or not os.getenv("UPSTAGE_API_KEY")):
        raise ValueError("Set OPENAI_API_KEY and UPSTAGE_API_KEY on the server")
    os.environ.update(
        GALPI_PREVIEW_DIR=str(Path(__file__).resolve().parents[1]),
        CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"),
        CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
        CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"),
        CHATNEXT_DATA=str(root / "preview"),
        GALPI_WORK_DATA=str(root / "work"),
    )
    if closed:
        return site()
    solar = production_provider(api_key=os.environ["UPSTAGE_API_KEY"])
    return site(bindings=[(LUNA, Luna()), (SOLAR, solar), *inkling()])


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Generate Galpi archive and registration codes")
    parser.add_argument("--rotate-access", metavar="ACCESS_FILE")
    args = parser.parse_args()
    # Display the issued values only to an interactive operator, never stdout.
    with open("/dev/tty", "w", encoding="utf-8") as terminal:
        codes = rotate_access(args.rotate_access) if args.rotate_access else initialize()
        terminal.write(f"보관 대화 열람 코드 {codes['archive']}\n회원가입 코드 {codes['invite']}\n")
