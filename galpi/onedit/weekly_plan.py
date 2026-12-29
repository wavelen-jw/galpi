"""Compose an editable personal plan in the same local Onedit runtime as weekly compilation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
import json

from fastapi import HTTPException

from . import weekly
from .policy import check


def _template(raw):
    if not raw or len(raw) > weekly.MAX_UPLOAD:
        return False
    try:
        weekly._content(raw)
    except (HTTPException, BadZipFile, ParseError, ValueError, KeyError):
        return False
    return True


def render(bridge, previous: bytes | None, title: str, period: str, tasks: list[dict]) -> tuple[bytes, bool]:
    """Return a new HWPX and whether we could reuse the previous plan's styles."""
    def line(value):
        return " ".join(value.split())

    plan = dict(title=line(title), period=line(period), tasks=[
        dict(title=line(task["title"]), details=[line(row) for row in task["details"]])
        for task in tasks
    ])
    check(plan["title"] and plan["period"] and tasks and all(t["title"] for t in plan["tasks"]),
          "editor_weekly_file", 422)
    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        with TemporaryDirectory(prefix="galpi-weekly-plan-") as tmp:
            root = Path(tmp)
            weekly._engine(bridge.assets, root)
            worker = Path(__file__).with_suffix(".mjs")
            (root / worker.name).write_bytes(worker.read_bytes())
            (root / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            if _template(previous):
                (root / "previous.hwpx").write_bytes(previous)
            result = weekly._worker(root, worker.name)
            output = (root / "result.hwpx").read_bytes()
            check(0 < len(output) <= weekly.MAX_UPLOAD, "editor_weekly_size", 413)
            return output, result["reused"]
    finally:
        weekly._SLOTS.release()
