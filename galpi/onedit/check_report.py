"""Offline readiness check for a report worker, independent of the live job queue."""

from io import BytesIO
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

from ..backend.extraction import _xml
from .assets import Config
from .collection_report import render


def check():
    config = Config("https://host.invalid", "https://editor.invalid")
    release, assets = config.assets()
    bridge = SimpleNamespace(config=config, release=release, assets=assets)
    result = render(bridge, "## 조판 확인\n\n○ 합성 자료 17건")
    if "error" in result:
        return result["error"]
    raw = result.get("hwpx")
    if not isinstance(raw, bytes):
        return "integrity"
    try:
        with ZipFile(BytesIO(raw)) as package:
            section = _xml(package, "Contents/section0.xml")
            if "합성 자료 17건" in "".join(section.itertext()):
                return "ok"
    except (BadZipFile, KeyError, ValueError):
        pass
    return "integrity"


if __name__ == "__main__":
    try:
        status = check()
    except Exception:
        status = "runtime"
    print("report_worker", status)
    raise SystemExit(0 if status == "ok" else 1)
