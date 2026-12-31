"""Resolve known QA commands before changing a child process's working directory."""
import os
import shutil


def qa_tool(name: str) -> str:
    if name == "node":
        # Support operator-installed Node, never an empty or relative PATH entry.
        search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    elif name in {"bash", "openssl", "sha256sum"}:
        search = os.defpath
    else:
        raise ValueError("unknown QA tool")
    executable = shutil.which(name, path=search) if search else None
    if not executable:
        raise FileNotFoundError(name)
    return executable
