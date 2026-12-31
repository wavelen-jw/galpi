"""Skip application checks only for a known, non-runtime documentation diff."""
import os
import re
import shutil
import subprocess

PROSE = frozenset({b"README.md", b"docs/INSTALL.md", b"docs/systemd/production.md", b"ci/README.md"})


def docs_only(base, head):
    if not all(re.fullmatch("[0-9a-f]{40}", ref) and ref != "0"*40 for ref in (base, head)):
        return False
    # Compare with the actual checkout (the merge commit on pull requests).
    # Report both sides of renames, including deleted source files.
    git = shutil.which("git", path=os.defpath)
    if not git:
        return False
    result = subprocess.run([git, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                             "--name-only", "-z", base, head, "--"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    paths = result.stdout.rstrip(b"\0").split(b"\0")
    return result.returncode == 0 and set(paths) <= PROSE


if __name__ == "__main__":
    docs = docs_only(os.environ.get("BASE_SHA", ""), os.environ.get("GITHUB_SHA", ""))
    print("docs=" + str(docs).lower())
