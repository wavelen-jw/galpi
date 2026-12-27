"""Isolated CPU/CUDA inference process. Only length-prefixed rasters enter this process."""
import hashlib
from functools import lru_cache
from importlib import import_module
import json
import os
from pathlib import Path
import sys

KOREAN = "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"
DETECT = "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"


def load(cuda):
    r = import_module("rapidocr")
    import onnxruntime as ort
    if cuda and "CUDAExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("cuda_unavailable")
    if not r.__file__:
        raise RuntimeError("missing_rapidocr")
    detector = Path(r.__file__).parent / "models/PP-OCRv6_det_small.onnx"
    rec = Path(sys.argv[1])
    for path, expected in ((detector, DETECT), (rec, KOREAN)):
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("model_digest")
    model = r.RapidOCR(params={
        "EngineConfig.onnxruntime.intra_op_num_threads": int(os.environ["OMP_NUM_THREADS"]),
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "EngineConfig.onnxruntime.use_cuda": cuda,
        "Global.use_cls": False, "Det.model_path": str(detector),
        "Rec.model_path": str(rec), "Rec.lang_type": r.LangRec.KOREAN,
        "Rec.ocr_version": r.OCRVersion.PPOCRV5,
    })
    for part in (model._load_det_model(), model._load_rec_model()):
        if cuda and "CUDAExecutionProvider" not in part.session.session.get_providers():
            raise RuntimeError("cuda_not_active")
    return model


@lru_cache(maxsize=1)
def table_model():
    directory = Path(sys.argv[1]).parent
    for name, digest in (
        ("inference.json", "abea237f1e53d3dc3bf7ea1321dfebe78552a6070e567dfc94028b622fd575e8"),
        ("inference.pdiparams", "357321c2845f0a035e8d118622649685a3cdb89d28b09a64e45a5a3df7a9fedc"),
    ):
        with (directory / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("table_digest")
    pi = import_module("paddle.inference")
    config = pi.Config(str(directory / "inference.json"), str(directory / "inference.pdiparams"))
    config.disable_glog_info()
    config.disable_gpu()
    config.disable_mkldnn()
    config.set_cpu_math_library_num_threads(int(os.environ["OMP_NUM_THREADS"]))
    return pi.create_predictor(config)


def rectangles(image):
    """PP-StructureV3 RT-DETR-L wired cells, 640px RGB and original scale factors."""
    import numpy as np
    cv2 = import_module("cv2")
    height, width = image.shape
    predictor = table_model()
    rgb = cv2.cvtColor(cv2.resize(image, (640, 640)), cv2.COLOR_GRAY2RGB)
    inputs = {"image": rgb.astype("float32").transpose(2, 0, 1)[None] / 255,
              "scale_factor": np.array([[640 / height, 640 / width]], "float32"),
              "im_shape": np.array([[640, 640]], "float32")}
    for name in predictor.get_input_names():
        predictor.get_input_handle(name).copy_from_cpu(inputs[name])
    predictor.run()
    boxes = predictor.get_output_handle(predictor.get_output_names()[0]).copy_to_cpu()
    return [(round(x), round(y), round(r-x), round(b-y))
            for _, score, x, y, r, b in boxes if score > .5 and r > x and b > y]


def grid(image, result):
    """Associate text with visible ruled rectangles. Preserve uncertain text in reading order."""
    cv2 = import_module("cv2")
    import numpy as np
    binary = cv2.threshold(image, 185, 255, cv2.THRESH_BINARY_INV)[1]

    def lines(pixels, x, y):
        return cv2.morphologyEx(pixels, cv2.MORPH_OPEN, np.ones((y, x), np.uint8))

    mask = cv2.dilate(lines(binary, 40, 1) | lines(binary, 1, 40), np.ones((3, 3), np.uint8))
    del binary
    _, labels, stats, _ = cv2.connectedComponentsWithStats(255 - mask)
    del mask
    cells = {i: [int(v) for v in (x, y, w, h)]
             for i, (x, y, w, h, area) in enumerate(stats)
             if i and w >= 20 and h >= 15 and area > w*h*.85 and x > 0 and y > 0}
    if len(cells) < 4:
        cells.clear()
    detected = []
    degraded = False
    if cells:
        try:
            detected = rectangles(image)
        except Exception:
            degraded = True
    rows = []
    for box, text in zip(result.boxes, result.txts, strict=True):
        x, y = box.mean(axis=0).astype(int)
        cell = cells.get(labels[y, x]) if 0 <= y < image.shape[0] and 0 <= x < image.shape[1] else None
        if detected:
            cell = next(([l, t, w, h] for l, t, w, h in detected
                         if l <= x < l+w and t <= y < t+h), None)
        rows.append([text, cell])
    return rows, degraded


def main():
    os.nice(5)
    cores = os.getenv("GALPI_OCR_CPUS")
    if cores:
        os.sched_setaffinity(0, {int(v) for v in cores.split(",")})
    cv2 = import_module("cv2")
    import numpy as np
    cv2.setNumThreads(1)
    cuda = os.getenv("GALPI_OCR_DEVICE", "cpu") == "cuda"
    model = None
    while header := sys.stdin.buffer.read(4):
        size = int.from_bytes(header, "big")
        if not 0 < size <= 48_000_000:
            break
        data = sys.stdin.buffer.read(size)
        if len(data) != size:
            break
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        del data
        try:
            if model is None:
                model = load(cuda)
            result = model(image)
        except Exception:
            if not cuda:
                raise
            cuda = False
            model = load(False)
            result = model(image)
        rows, degraded = grid(image, result) if result.txts else ([], False)
        # Keep the models warm, not the previous user's raster or recognized rows.
        del image, result
        print(json.dumps([cuda, rows, degraded], ensure_ascii=True), flush=True)
        del rows


if __name__ == "__main__":
    main()
