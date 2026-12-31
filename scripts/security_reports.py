"""Reject incomplete policy scans and compare two local Trivy image reports."""
from collections import Counter
import json
from pathlib import Path
import re
import sys


def sources():
    extensions = {".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
    for root in ("galpi", "scripts", "tests", "web"):
        for path in Path(root).rglob("*"):
            if path.suffix in extensions and path.is_file():
                yield path.as_posix()


def check_policy(report, expected):
    expected = set(expected)
    missing = expected - set(report["paths"]["scanned"])
    errors = report["errors"]
    findings = report["results"]
    if not expected or missing or errors or findings:
        raise ValueError(f"Semgrep missing={sorted(missing)} errors={len(errors)} findings={len(findings)}")
    print("Semgrep complete", len(expected))


def severe(report):
    if report["ArtifactType"] != "container_image":
        raise ValueError("expected a container image")
    sections = report["Results"]
    if not {"debian", "python-pkg"} <= {part["Type"] for part in sections}:
        raise ValueError("missing OS or Python inventory")
    return Counter(
        (part["Type"], issue["PkgName"], issue["VulnerabilityID"], issue["Severity"])
        for part in sections for issue in part.get("Vulnerabilities", [])
        if issue["Severity"] in ("HIGH", "CRITICAL")
    )


def check_images(previous, current):
    old, new = severe(previous), severe(current)
    extra = new - old
    print("High and critical", old.total(), "->", new.total())
    if extra:
        raise ValueError(f"New high or critical findings {dict(extra)}")


def pins(path, hashed=False):
    result = {}
    for line in Path(path).read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        pattern = r"([\w.\[\]-]+)==([\w.]+)"
        match = re.fullmatch(pattern + (r" --hash=sha256:[a-f0-9]{64}" if hashed else ""), line)
        if not match or match[1].lower() in result:
            raise ValueError(f"invalid or duplicate requirement in {path}")
        result[match[1].lower()] = match[2]
    return result


def check_locks():
    app = pins("requirements.lock")
    app["psycopg-binary"] = app["psycopg[binary]"]
    if pins("ci/wheels/host.txt", True) != app:
        raise ValueError("host wheel lock drift")
    link = pins("requirements-link.txt")
    if pins("ci/wheels/link.txt", True) != link:
        raise ValueError("link wheel lock drift")
    app.update(link)
    for test in ("pytest", "iniconfig", "pluggy", "pygments"):
        app.pop(test, None)
    if pins("ci/wheels/runtime.txt", True) != app:
        raise ValueError("runtime wheel lock drift")
    ocr = pins("ci/wheels/ocr.txt", True)
    if not pins("requirements-ocr.txt").items() <= ocr.items():
        raise ValueError("OCR wheel lock drift")
    if set(pins("ci/wheels/bootstrap.txt", True)) != {"pip"}:
        raise ValueError("missing pip lock")
    images = [line.split()[1] for line in Path("Dockerfile").read_text().splitlines()
              if line.upper().startswith("FROM ")]
    if not images or any(not re.fullmatch(r"\S+@sha256:[a-f0-9]{64}", image) for image in images):
        raise ValueError("unverified container base")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["locks"]:
            check_locks()
        case ["sources"]:
            for name in sorted(sources()):
                sys.stdout.buffer.write(name.encode() + b"\0")
        case ["policy", path]:
            check_policy(json.loads(Path(path).read_text()), sources())
        case ["images", old, new]:
            check_images(json.loads(Path(old).read_text()), json.loads(Path(new).read_text()))
        case _:
            sys.exit("expected locks, sources, policy REPORT or images PREVIOUS CURRENT")
