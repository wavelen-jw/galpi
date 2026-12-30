import io
import time
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from galpi.backend import extraction, ocr
from galpi.onedit import weekly


def sections():
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for i in range(2):
            archive.writestr(f"Contents/section{i}.xml", "<section><p/></section>")
    return buf.getvalue()


def test_weekly_xml_limits_span_sections(monkeypatch):
    data = sections()
    assert weekly._content(data, 2)[1] == ["p", "p"]
    monkeypatch.setattr(extraction, "MAX_XML_NODES", 3)
    with pytest.raises(extraction.ExtractionLimit):
        weekly._content(data, 2)


def test_weekly_deadline_and_size(monkeypatch):
    data = sections()
    ticks = iter([0, 51])
    monkeypatch.setattr(weekly, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(HTTPException, match="editor_weekly_timeout"):
        weekly._content(data, 2)
    monkeypatch.setattr(weekly, "MAX_UPLOAD", len(data)-1)
    with pytest.raises(HTTPException, match="editor_weekly_size"):
        weekly._content(data, 2)


def test_ocr_rejects_relative_interpreter(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    binary = tmp_path / "python"
    binary.touch()
    monkeypatch.setenv("GALPI_OCR_PYTHON", "python")
    monkeypatch.setenv("GALPI_OCR_MODEL", str(binary))
    monkeypatch.setattr(ocr, "_worker", None)
    monkeypatch.setattr(ocr, "_retry", 0)
    monkeypatch.setattr(ocr.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected worker"))
    assert ocr._infer(b"", time.monotonic()+1) is None


def test_runtime_checks_survive_optimized_python():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    skipped = [(str(path.relative_to(root)), node.lineno)
               for path in sorted((root / "galpi").rglob("*.py"))
               for node in ast.walk(ast.parse(path.read_bytes()))
               if isinstance(node, ast.Assert)]
    assert not skipped, skipped
