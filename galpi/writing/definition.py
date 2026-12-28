"""Read the fixed, reviewed writing packages. Never open a user-supplied path."""
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).parent
STEPS = ("1차 집필", "2차 편집", "출력 서식", "한 쪽 분량")


def sections(text):
    chunks = re.split(r"^## (.+)$", text, flags=re.MULTILINE)
    names = chunks[1::2]
    if len(set(names)) != len(names):
        raise ValueError("duplicate instruction section")
    return {k: v.strip() for k, v in zip(names, chunks[2::2])}


def _load():
    manifest = ROOT / "catalog.json"
    if manifest.is_symlink():
        raise ValueError("writing catalog")
    pins = json.loads(manifest.read_text("utf8"))
    for key in ("policy-report", "press-release", "speaking-notes"):
        file = ROOT / key / "SKILL.md"
        if file.is_symlink() or file.parent.is_symlink():
            raise ValueError(key)
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != pins[key]:
            raise ValueError(key)
        header, body = raw.decode().split("\n---\n", 1)
        meta = dict(line.split(": ", 1) for line in header.splitlines()[1:])
        if meta["name"] != key or meta["steps"] not in ("1","2"):
            raise ValueError(key)
        yield key, (meta, sections(body))


PACKAGES = dict(_load())
