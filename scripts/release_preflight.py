"""Exercise the assembled candidate before push/switch, without production services."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from scripts.form_lab.bundle import check_distribution
from scripts.galpi_release import git, system_tool
from scripts.stage_onedit import LIVE_KITS, check_pair


def verify(directory, revision, version):
    if (directory / "revision").read_text().strip() != revision:
        raise ValueError("배포 후보 커밋 불일치")
    app = directory / "app"
    dist = app / "dist"
    kit = app / ".onedit/current"
    stamp = (dist / "onedit.json").read_bytes()
    if stamp != (kit / "release.json").read_bytes():
        raise ValueError("빌드와 온편집 런타임 불일치")
    editor = check_pair(kit)
    check_distribution(dist / "forms", kit=kit)
    for item in ("scripts/galpi_connectors_upgrade.sql", "scripts/check_connector_schema.py",
                 "galpi/connectors.sql", "docs/CONNECTORS.md", "docs/CONNECTOR-TOOLS.md"):
        if not (app / item).is_file() or (app / item).read_bytes() != Path(item).read_bytes():
            raise ValueError("커넥터 DB 갱신 파일 또는 관리자 안내서 불일치")
    for artifact in ("galpi_forms_upgrade.sql", "check_form_schema.py"):
        expected = Path("scripts") / artifact
        if (app / expected).read_bytes() != expected.read_bytes():
            raise ValueError("서식 DB 전환 도구 불일치")
    if kit.resolve() != (app / ".onedit/releases" / editor).resolve():
        raise ValueError("온편집 경로 불일치")
    if f"<span>온AI 베타 {version}</span><span>온편집 {editor}</span>" not in (dist / "about/index.html").read_text():
        raise ValueError("이용 안내 버전 불일치")
    pin = LIVE_KITS.get(editor)
    if pin:
        inventory = (directory / "server/runtime/runtime-files.json").read_bytes()
        if (sha256(inventory).hexdigest() != pin["inventory"]
                or (dist / "onedit-live.app").read_text().strip() != pin["app"]
                or (dist / "onedit-live.sha256").read_text().strip() != pin["sdkManifest"]):
            raise ValueError("공동편집 서버와 SDK 불일치")
    elif (directory / "server").exists() or (dist / "onedit-live.app").exists():
        raise ValueError("공동편집 키트 누락")
    return editor


def preflight(directory):
    root = Path.cwd()
    revision = git("rev-parse", "HEAD")
    version = json.loads(Path("package.json").read_text())["version"]
    editor = verify(directory, revision, version)
    print("Candidate", revision, version, editor, flush=True)
    app = directory / "app"
    for path in Path("galpi").rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts and path.read_bytes() != (app / path).read_bytes():
            raise ValueError(f"배포 서버 코드 불일치 {path}")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LD_LIBRARY_PATH", "GALPI_TEST_PG_BIN",
                                     "PLAYWRIGHT_BROWSERS_PATH", "FONTCONFIG_FILE", "CHROME_BIN") if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join([str(app), str(app / "link-deps"), str(root), os.getenv("GALPI_TEST_PG_DRIVER", str(root))]),
               CHECK_SAVED_SELECTION="1", PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    bash = system_tool("bash")
    subprocess.run([bash, "scripts/isolated_postgres.sh", bash, "-ec",
                    'cd "$1" && "$2" -c "from galpi.operations import check_ocr; check_ocr()" && "$2" -m scripts.check_form_schema --rehearse && exec "$2" -m scripts.galpi_browser_smoke', "check", str(app), sys.executable],
                   env=env, check=True)
    if verify(directory, revision, version) != editor:
        raise ValueError("검증 중 온편집 변경")


if __name__ == "__main__":
    preflight(Path(sys.argv[1]).resolve(strict=True))
