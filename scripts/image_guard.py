"""Check the Galpi runtime filesystem in the image build, never suppress scanner findings."""
import os
from pathlib import Path
import stat

# One Debian source issue can cover several installed binary packages.
# Presence invalidates the previous non-applicability decision, not proof of exploitability.
REVIEW = {
    "sqlite3": ("CVE-2026-119586",),
    "curl": ("CVE-2026-12064",),
    "krb5kdc": ("CVE-2026-137717", "CVE-2026-144715"),
    "kadmind": ("CVE-2026-144715",),
    "systemd-homed": ("CVE-2026-16742",),
    "tpm2daemon": ("CVE-2026-24882",),
    "cupsd": ("CVE-2026-34980", "CVE-2026-34990"),
    "tiffcrop": ("CVE-2026-52490",),
    "cups/backend/ipp": ("CVE-2026-55453",),
    "libxml2mod*.so*": ("CVE-2026-74860",),
    "libxml2.py": ("CVE-2026-74860",),
    "dpkg-source": ("CVE-2026-91094",),
    "Archive/Tar.pm": ("CVE-2026-9538",),
}
SANDBOX = "usr/lib/chromium/chrome-sandbox"


def inspect_file(path, mode):
    reasons = set(REVIEW.get(path.name, ()))
    if path.name in {"Tar.pm", "ipp"} or path.name.startswith("libxml2mod"):
        for pattern, issues in REVIEW.items():
            if path.match(pattern):
                reasons.update(issues)
    if path.as_posix() != SANDBOX and mode & (stat.S_ISUID | stat.S_ISGID):
        reasons.add("unexpected-setid")
    return reasons


def fail(error):
    raise error


def verify(root):
    sandbox = (root / SANDBOX).lstat()
    if not stat.S_ISREG(sandbox.st_mode) or sandbox.st_uid != 0 or stat.S_IMODE(sandbox.st_mode) != 0o4755:
        raise ValueError("Chromium sandbox must remain root-owned and mode 4755")
    errors = {}
    for directory in ("usr", "opt", "app", "bin", "sbin", "lib", "lib64"):
        base = root / directory
        if not base.exists() or base.is_symlink():
            continue
        for parent, _, names in os.walk(base, onerror=fail):
            for name in names:
                path = Path(parent) / name
                relative = path.relative_to(root)
                if reasons := inspect_file(relative, path.lstat().st_mode):
                    errors[str(relative)] = sorted(reasons)
    if errors:
        raise ValueError(f"Image requires privilege or CVE review: {errors}")
    print("Image privilege and component review passed", len(set().union(*REVIEW.values())), "CVEs")


if __name__ == "__main__":
    verify(Path("/"))
