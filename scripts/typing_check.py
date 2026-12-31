"""Compare full Pyright diagnostics by file and rule. Never refresh the baseline in CI."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

root = Path.cwd()
out = root / "output/qa"
out.mkdir(exist_ok=True, parents=True)
result = subprocess.run(
    [root / "node_modules/.bin/pyright", "--outputjson"], capture_output=True
)
if result.returncode not in (0, 1):
    sys.exit(result.stderr.decode())
report = json.loads(result.stdout)
(out / "pyright.json").write_bytes(result.stdout)
counts = Counter()
for issue in report["generalDiagnostics"]:
    path = Path(issue["file"]).relative_to(root)
    counts[f"{path} {issue.get('rule', 'unknown')}"] += 1
baseline = Path("ci/typing-baseline.json")
if sys.argv[1:] == ["--record"]:
    baseline.write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n")
delta = counts - Counter(json.loads(baseline.read_text()))
print(report["summary"], "additional diagnostics", dict(delta))
if not report["summary"]["filesAnalyzed"] or delta:
    sys.exit(1)
