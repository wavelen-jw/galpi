"""Prepare local OCR assets in a new candidate before its file inventory is sealed."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil


def stage(app: Path):
    root = Path(__file__).resolve().parents[1]
    # Do not guess an interpreter in production or use a PATH lookup.
    python = Path(os.getenv("GALPI_OCR_PYTHON",root/".venv-ocr/bin/python"))
    weights = Path(os.getenv("GALPI_OCR_MODEL",root/".models/ocr/ko.onnx"))
    if not python.is_absolute() or not python.is_file() or not os.access(python,os.X_OK):
        raise ValueError("ocr_interpreter")
    if not weights.is_absolute() or weights.name!="ko.onnx":
        raise ValueError("ocr_weights")
    if not (app/"galpi/backend/ocr_worker.py").is_file():
        raise ValueError("ocr_candidate")
    manifest=root/"docs/ocr-models.sha256"
    sources=[]
    for line in manifest.read_text().splitlines():
        expected, rel = line.split()
        source = weights.with_name(Path(rel).name)
        with source.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=expected:
                raise ValueError("ocr_checksum")
        sources.append((source,app/rel))
    # Use the dedicated virtualenv in place (it is not relocatable).
    # Refuse to overwrite any existing runtime or model.
    target=app/".venv-ocr"
    if python.parent.name!="bin" or python.name!="python" or not (python.parent.parent/"pyvenv.cfg").is_file():
        raise ValueError("ocr_virtualenv")
    target.symlink_to(python.parent.parent,target_is_directory=True)
    for source,dest in sources:
        dest.parent.mkdir(parents=True,exist_ok=True)
        with source.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src,dst)
    check=app/"docs/ocr-models.sha256"
    check.parent.mkdir(parents=True,exist_ok=True)
    if not check.exists():
        with check.open("xb") as f:
            f.write(manifest.read_bytes())
    elif check.read_bytes()!=manifest.read_bytes():
        raise ValueError("ocr_manifest")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app",type=Path)
    stage(parser.parse_args().app.resolve(strict=True))
