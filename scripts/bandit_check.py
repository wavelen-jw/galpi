"""Fail CI on incomplete Bandit scans, high severity, or new medium findings."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys


def findings(report):
    if report["errors"] or not report["metrics"]["_totals"]["loc"]:
        raise ValueError("Incomplete Bandit scan")
    counts = Counter()
    for issue in report["results"]:
        severity = issue["issue_severity"]
        if severity == "LOW":
            continue
        path = Path(issue["filename"])
        rule = issue["test_id"]
        if severity != "MEDIUM":
            raise ValueError(f"Unexpected severity {severity} {path} {rule}")
        lines = path.read_text().splitlines()
        code = "\n".join(lines[n - 1].strip() for n in issue["line_range"])
        if not code:
            raise ValueError("Missing Bandit location")
        fingerprint = hashlib.sha256(code.encode()).hexdigest()[:20]
        counts[f"{path} {rule} {fingerprint}"] += 1
    return counts


if __name__ == "__main__":
    current = findings(json.loads(Path("output/qa/bandit.json").read_text()))
    baseline = Path("ci/bandit-baseline.json")
    if sys.argv[1:] == ["--record"]:
        baseline.write_text(json.dumps(current, sort_keys=True, indent=2) + "\n")
    delta = current - Counter(json.loads(baseline.read_text()))
    print("Bandit medium", current.total(), "additional findings", dict(delta))
    if delta:
        sys.exit(1)
