"""Bounded, server-local recognition. No shell, temporary image paths or external API."""
import atexit
import json
from pathlib import Path
import io
import os
import shutil
import subprocess
import sys
import threading
import time

from PIL import Image, ImageOps

# Restrict decoder selection before Pillow inspects an uploaded header.
UPLOAD_FORMATS = ("JPEG", "PNG", "WEBP")
_slots = threading.BoundedSemaphore(2)


_ROOT = Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_worker = None
_retry = 0.0
_diagnostic = threading.local()


def resources():
    return (Path(os.getenv("GALPI_OCR_PYTHON", _ROOT / ".venv-ocr/bin/python")),
            Path(os.getenv("GALPI_OCR_MODEL", _ROOT / ".models/ocr/ko.onnx")))


def _stop():
    global _worker
    if _worker is not None:
        _worker.kill()
        _worker.wait()
        for pipe in (_worker.stdin, _worker.stdout):
            if pipe is not None:
                pipe.close()
        _worker = None


atexit.register(_stop)


def _infer(data, deadline):
    """One reusable child per web process. Bound both waiting and native inference."""
    global _worker, _retry
    if not _lock.acquire(timeout=max(0, min(30, deadline - time.monotonic()))):
        raise TimeoutError
    try:
        if time.monotonic() < _retry:
            _diagnostic.reason = "ocr_backoff"
            return None
        if _worker is None:
            python, weights = resources()
            if not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
                _diagnostic.reason = "ocr_interpreter"
                return None
            if not weights.is_absolute() or not weights.is_file():
                _diagnostic.reason = "ocr_weights"
                return None
            threads = str(max(1, min(4, int(os.getenv("GALPI_OCR_THREADS", "1")))))
            env = {k: os.environ[k] for k in ("CUDA_VISIBLE_DEVICES",
                   "GALPI_OCR_CPUS", "GALPI_OCR_DEVICE") if k in os.environ}
            env["PATH"] = os.defpath
            libraries = os.getenv("LD_LIBRARY_PATH", "").split(os.pathsep)
            if paths := os.pathsep.join(path for path in libraries if os.path.isabs(path)):
                env["LD_LIBRARY_PATH"] = paths
            env.update(FLAGS_use_mkldnn="0", FLAGS_use_onednn="0", OMP_NUM_THREADS=threads, OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS=threads)
            _worker = subprocess.Popen(
                # Operator-configured interpreter, fixed worker and argv, no shell or upload path.
                # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-tainted-env-args.dangerous-subprocess-use-tainted-env-args
                [str(python), "-I", str(Path(__file__).with_name("ocr_worker.py")), str(weights)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        child = _worker
        if child.stdin is None or child.stdout is None:
            raise OSError("missing_ocr_pipe")
        timer = threading.Timer(max(0, min(35, deadline - time.monotonic())), child.kill)
        timer.start()
        try:
            child.stdin.write(len(data).to_bytes(4, "big"))
            child.stdin.write(data)
            child.stdin.flush()
            return json.loads(child.stdout.readline(4_000_000))
        finally:
            timer.cancel()
    except (OSError, ValueError):
        _stop()
        _diagnostic.reason = "ocr_worker_exit"
        _retry = time.monotonic() + 30
        return None
    finally:
        _lock.release()


def run_poppler(tool, args, data, *, stdout, timeout):
    """Keep document converters independent of the web process's configuration."""
    if tool == "pdftotext":
        limits = ["--as=536870912", "--fsize=16000000", "--cpu=12"]
    elif tool in ("pdfimages", "pdftoppm"):
        limits = ["--as=805306368", "--cpu=10"]
    else:
        raise ValueError("unsupported_pdf_tool")
    command = shutil.which(tool, path=os.defpath)
    limit = shutil.which("prlimit", path=os.defpath)
    if not command or not limit:
        raise FileNotFoundError
    return subprocess.run(
        [sys.executable, "-I", "-S", str(Path(__file__).with_name("pdf_guard.py")),
         limit, "--core=0", *limits, "--", command, *args],
        input=data, stdout=stdout, stderr=subprocess.DEVNULL, timeout=timeout, check=True,
        cwd="/", env={"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": "/nonexistent", "OMP_THREAD_LIMIT": "1"},
    )


class ScanBudget:
    """One budget per upload, also shared by all members of an archive."""

    def __init__(self, *, background=False):
        self.background = background
        self.pending = []
        self.failed = []
        self.cells = {}
        self.left = 20
        self.deadline = 0.0

    def _run(self, tool, args, data):
        if not self.deadline:
            self.deadline = time.monotonic() + 180
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return run_poppler(tool, args, data, stdout=subprocess.PIPE, timeout=min(12, remaining)).stdout

    def read(self, data, warnings, page=None):
        from ..ops_log import current, emit
        if not current.get():
            return self._read(data,warnings,page)
        start=time.monotonic()
        text=""
        _diagnostic.reason=None
        page_warnings=set()
        try:
            text=self._read(data,page_warnings,page)
            return text
        finally:
            warnings.update(page_warnings)
            codes={"ocr_unavailable":503,"ocr_busy":503,"ocr_limit":504,"ocr_empty":422,"ocr_failed":422}
            reason="ocr_text" if text else next((k for k in codes if k in page_warnings),"ocr_failed")
            if reason=="ocr_unavailable" and _diagnostic.reason:
                reason=_diagnostic.reason
            emit("ocr.read",ms=(time.monotonic()-start)*1000,status=codes.get(reason,200 if text else 503),
                 data={"pages":1,"count":len(text),"termination":reason})

    def _read(self,data,warnings,page):
        self.cells = {}
        if not self.deadline:
            self.deadline = time.monotonic() + 180
        if not self.left or time.monotonic() >= self.deadline:
            warnings.add("ocr_limit")
            return ""
        self.left -= 1
        if not _slots.acquire(timeout=min(30, max(0, self.deadline - time.monotonic()))):
            warnings.add("ocr_busy")
            return ""
        try:
            if page is not None:
                # pdftoppm emits a single bounded grayscale raster on stdout.
                data = self._run("pdftoppm", ["-f", str(page), "-l", str(page),
                                 "-singlefile", "-scale-to", "2400", "-gray", "-"], data)
            else:
                with Image.open(io.BytesIO(data), formats=UPLOAD_FORMATS) as image:
                    if image.width * image.height > 24_000_000:
                        raise ValueError
                    # This image is private to this request. Avoid a second
                    # full-resolution copy before downscaling a large scan.
                    ImageOps.exif_transpose(image, in_place=True)
                    image.thumbnail((3200, 3200))
                    out = io.BytesIO()
                    # This lossless raster only crosses a local pipe.
                    image.convert("RGBA").save(out, "PNG", compress_level=1)
                    data = out.getvalue()
            result = _infer(data, self.deadline)
            if result and result[1]:
                cuda, rows, degraded = result
                if degraded:
                    warnings.add("ocr_grid_fallback")
                if os.getenv("GALPI_OCR_DEVICE") == "cuda" and not cuda:
                    warnings.add("ocr_cpu_fallback")
                warnings.update(("ocr_text", "ocr_korean_v5"))
                self.cells = {i: box for i, (_, box) in enumerate(rows, 1) if box}
                return "\n".join(" ".join(line.splitlines()) for line, _ in rows)
            warnings.add("ocr_unavailable" if result is None else "ocr_empty")
            return ""
        except FileNotFoundError:
            warnings.add("ocr_unavailable")
        except (subprocess.TimeoutExpired, TimeoutError):
            warnings.add("ocr_limit")
        except (ValueError, OSError, subprocess.CalledProcessError):
            warnings.add("ocr_failed")
        finally:
            _slots.release()
        return ""
