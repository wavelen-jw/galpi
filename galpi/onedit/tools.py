"""Resolve operator-installed tools before entering a document workspace."""
import os
import shutil
from pathlib import Path


def installed(name):
    # Keep custom Node/Chrome installations, but never search the working directory.
    paths = (entry for entry in os.get_exec_path() if os.path.isabs(entry))
    return shutil.which(name, path=os.pathsep.join(paths))


def browser_binary():
    configured = os.getenv("CHROME_BIN")
    if not configured:
        return installed("google-chrome") or installed("chromium")
    if not Path(configured).is_absolute():
        raise ValueError("absolute_chrome_bin_required")
    return configured
