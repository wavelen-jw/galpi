"""Run a synthetic document probe in a local, disconnected Galpi container."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace


def check_previews(bridge, hwpx_key):
    from io import BytesIO
    from PIL import Image
    from galpi.backend.store import digest
    from galpi.card_preview import render

    pdf = BytesIO()
    Image.new("RGB", (320, 180), "blue").save(pdf, "PDF")
    key = digest(pdf.getvalue())
    (bridge.store.file_dir / key).write_bytes(pdf.getvalue())
    for kind, source in (("pdf", key), ("hwpx", hwpx_key)):
        result = render(bridge.store, bridge.assets, source, kind)
        if not result:
            raise RuntimeError(f"missing {kind} preview")
        with Image.open(BytesIO(result), formats=["WEBP"]) as preview:
            preview.load()
            if preview.width != 480 or not 0 < preview.height <= 240:
                raise RuntimeError(f"invalid {kind} preview")
    print("PASS isolated PDF and HWPX previews")


def compile_sample():
    from galpi.backend.store import digest
    from galpi.collection_compile import compile_ordered
    from galpi.onedit import weekly
    from galpi.onedit.assets import Config

    _, assets = Config("https://host.invalid", "https://editor.invalid").assets()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        weekly._engine(assets, directory)
        (directory / "form.hwpx").write_bytes(Path(weekly.__file__).with_name("blank-1.8.0.hwpx").read_bytes())
        (directory / "sample.mjs").write_text("""
import {readFileSync,writeFileSync} from 'node:fs';
import {HwpDocument,initSync} from './engine.mjs';
initSync({module:readFileSync('engine.wasm')});
for (let i=0; i<2; i++) {
  const doc=HwpDocument.openExternalDocument(readFileSync('form.hwpx'),'hwpx');
  const text='갈피 합성 문서 '+(i+1);
  doc.insertText(0,0,0,text);
  if (doc.getTextRange(0,0,0,text.length)!==text) throw Error('sample');
  writeFileSync(i+'.hwpx',doc.exportHwpx());
  doc.free();
}
writeFileSync('result.json','{}');
""", encoding="utf-8")
        weekly._worker(directory, "sample.mjs")
        items = []
        for i in range(2):
            data = (directory / f"{i}.hwpx").read_bytes()
            key = digest(data)
            (directory / key).write_bytes(data)
            items.append({"hash": key})
        bridge = SimpleNamespace(assets=assets, store=SimpleNamespace(file_dir=directory))
        check_previews(bridge, items[0]["hash"])
        result = compile_ordered(bridge, items)
        if result.get("error") or result.get("pages") != 2 or len(result["files"]) != 2:
            raise RuntimeError("compile verification failed")
        print("PASS HWPX collection: two generated inputs, two pages, verified content and digest")


def embed_sample():
    from importlib import import_module
    from importlib.metadata import version
    import numpy as np
    from galpi.core import nemotron
    from galpi.backend import embeddings

    # The additional Python packages also affect web startup.
    import_module("galpi.standalone")
    import_module("galpi.website")
    if version("torch").split("+")[0] != "2.11.0" or version("transformers") != "5.8.0":
        raise RuntimeError("unexpected embedding runtime")
    with nemotron.selected():
        if embeddings.contract() != nemotron.CONTRACT:
            raise RuntimeError("unexpected embedding contract")
        queries = np.stack(embeddings.encode(["도서관 운영 시간", "자동차 검사일"], "query"))
        docs = np.stack(embeddings.encode(["도서관은 오후 5시까지 운영합니다.", "자동차 검사는 7월 3일입니다."], "passage"))
    for batch in (queries, docs):
        if batch.shape != (2, 2048) or not np.allclose(np.linalg.norm(batch, axis=1), 1, atol=0.001):
            raise RuntimeError("invalid vectors")
    if (queries @ docs.T).argmax(axis=1).tolist() != [0, 1]:
        raise RuntimeError("unexpected top match")
    print("PASS Nemotron CPU: 2048 dimensions, normalized, two synthetic matches")


def inside(mode):
    if mode == "compile":
        compile_sample()
    elif mode == "embed":
        embed_sample()
    elif mode == "ocr":
        from galpi.operations import check_ocr
        check_ocr()
        print("PASS Korean OCR: synthetic PNG and scanned PDF")
    elif mode == "report":
        from galpi.onedit.check_report import check
        status = check()
        print("report_worker", status)
        if status != "ok":
            raise SystemExit(1)


def command(image, mode):
    cmd = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
           "--user", "10001:10001", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
           "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m,mode=1777", "--cpus=2",
           "--memory=3600m" if mode == "embed" else "--memory=1500m",
           "-e", "OPENBLAS_NUM_THREADS=1", "-e", "OMP_NUM_THREADS=1"]
    mounts = {
        "ocr": (("GALPI_OCR_RUNTIME", "/opt/ocr", "pyvenv.cfg"),
                ("GALPI_OCR_WEIGHTS", "/models/ocr", "ko.onnx")),
        "embed": (("GALPI_EMBED_RUNTIME", "/opt/embed", "torch/__init__.py"),
                  ("GALPI_EMBED_WEIGHTS", "/models/nemotron", "model.safetensors")),
    }
    for key, target, marker in mounts.get(mode, ()):
        path = Path(os.getenv(key, ""))
        if (not path.is_absolute() or not path.is_dir() or path.resolve() != path
                or path == Path("/") or any(c in str(path) for c in ',\n\r"')):
            raise ValueError(key + " must name a dedicated absolute directory")
        if not (path / marker).is_file():
            raise ValueError(key + " missing " + marker)
        cmd.extend(["--mount", f"type=bind,src={path},dst={target},readonly"])
    if mode == "ocr":
        script = Path(__file__).resolve()
        manifest = script.with_name("ocr-models.sha256")
        if not manifest.exists():
            manifest = script.parents[1] / "docs/ocr-models.sha256"
        if not manifest.is_file() or "," in str(manifest):
            raise ValueError("missing OCR manifest")
        cmd.extend(["--mount", f"type=bind,src={manifest},dst=/app/docs/ocr-models.sha256,readonly",
                    "-e", "GALPI_OCR_DEVICE=cpu", "-e", "GALPI_OCR_THREADS=1",
                    "-e", "GALPI_OCR_PYTHON=/opt/ocr/bin/python", "-e", "GALPI_OCR_MODEL=/models/ocr/ko.onnx"])
    if mode == "embed":
        cmd.extend(["-e", "PYTHONPATH=/opt/embed", "-e", "ASTRA_NEMOTRON_DIR=/models/nemotron",
                    "-e", "CHATNEXT_EMBED_DEVICE=cpu", "-e", "HF_HUB_OFFLINE=1",
                    "-e", "TRANSFORMERS_OFFLINE=1", "-e", "HF_HOME=/tmp/hf",
                    "-e", "USER=galpi", "-e", "TORCHINDUCTOR_CACHE_DIR=/tmp/torch-inductor"])
    if not image or image.startswith("-"):
        raise ValueError("local image required")
    return cmd + ["-i", image, "python", "-", "--inside", mode]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("mode", choices=("compile", "report", "ocr", "embed"))
    args = parser.parse_args()
    try:
        cmd = command(args.image, args.mode)
    except ValueError as exc:
        parser.error(str(exc))
    result = subprocess.run(cmd, input=Path(__file__).read_bytes())
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    if sys.argv[0] == "-" and sys.argv[1:2] == ["--inside"]:
        inside(sys.argv[2])
    else:
        main()
