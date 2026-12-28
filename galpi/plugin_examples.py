"""Only fixed, synthetic examples are downloadable. Never bundle user files."""
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from starlette.exceptions import HTTPException

_ROOT = Path(__file__).resolve().parents[1] / "docs/examples"
_OFFICE = ('office-fund', 'office-deadline', 'office-progress', 'office-minutes', 'office-clauses', 'office-series')
_SAMPLES = {
    **{key: key + ".html" for key in _OFFICE},
    "html": "checklist.html", "zip": "agenda.zip",
    "travel": "travel.html", "budget": "budget.html", "project": "project.html", "requests": "requests.html",
    "bridge": "handoff.html", "url": "web-apps.json",
}


def example(kind):
    if not isinstance(kind, str) or kind not in _SAMPLES:
        raise HTTPException(400, "예제 유형을 확인하세요.")
    filename = _SAMPLES[kind]
    try:
        if kind in _OFFICE:
            folder = _ROOT / "office"
            # Only repository assets selected from the fixed list above.
            template = (folder / "index.html").read_text(encoding="utf8")
            content = template.replace("/*STYLE*/", (folder / "style.css").read_text(encoding="utf8")).replace(
                "/*APP*/", (folder / (kind.removeprefix("office-") + ".js")).read_text(encoding="utf8")
            ).replace("/*WORK*/", (folder / "work.js").read_text(encoding="utf8")).encode()
        elif kind == "zip":
            output = BytesIO()
            with ZipFile(output, "w") as archive:
                for name in ("index.html", "agenda.css", "agenda.js"):
                    archive.writestr(ZipInfo(name), (_ROOT / "agenda" / name).read_bytes(), ZIP_DEFLATED)
            content = output.getvalue()
        else:
            content = (_ROOT / filename).read_bytes()
    except OSError:
        raise HTTPException(503, "예제 파일이 없습니다. 관리자에게 설치 상태를 확인해 주세요.") from None
    return dict(filename=filename, base64=b64encode(content).decode("ascii"))
