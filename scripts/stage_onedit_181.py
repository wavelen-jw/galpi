"""Stage the isolated A kit without moving the public release selector."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.stage_onedit import ROOT, check_pair, install, require, sha

VERSION = "1.8.1"
PINS = {
    "onedit-ai-host-sdk-1.8.1.tgz": "93ec0fe8024f832ade3519f1cf0e8cf2da9fcf1706cc77c38d8485e2540bc39f",
    "onedit-sdk-editor-runtime.tar.gz": "e0e588aa20c774b231fb21ed41ba3b4deb91017ac596064e1a348e0b278158a3",
    "onedit-link-workspace.tar.gz": "a2277ecfe9209bec0bdf1ddfba986fc7c5bc1fd06fc92f4e83a2126b364bbf54",
}


def stage(directory: Path, root: Path = ROOT):
    def read(name, limit):
        with (directory / name).open("rb") as stream:
            data = stream.read(limit + 1)
        require(len(data) <= limit, "oversized asset")
        if name in PINS:
            require(sha(data) == PINS[name], "development asset mismatch")
        return data

    read("onedit-link-workspace.tar.gz", 96 << 20)
    target = root / "releases" / VERSION
    target.parent.mkdir(parents=True, exist_ok=True)
    hashes = tuple(PINS.values())[:2]
    with TemporaryDirectory(dir=target.parent) as td:
        install(Path(td), VERSION, hashes, tuple(PINS)[:2], read)
        if not target.exists():
            Path(td).rename(target)
    require(
        not target.is_symlink() and check_pair(target, hashes) == VERSION,
        "mismatched kit",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    stage(parser.parse_args().directory)
