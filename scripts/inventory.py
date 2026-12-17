"""First-party Python import edges and installed npm license metadata."""

import ast
import json
from collections import Counter
from pathlib import Path

out = Path("output/qa")
out.mkdir(exist_ok=True, parents=True)
edges = {}
for base in ("galpi", "chatnext", "astra_agent", "scripts"):
    for path in sorted(Path(base).rglob("*.py")):
        if "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            if isinstance(node, ast.ImportFrom):
                names.update(
                    "." * node.level + (node.module or "") + "." + a.name
                    for a in node.names
                )
        edges[str(path)] = sorted(names)
(out / "imports.json").write_text(json.dumps(edges, indent=2))
packages = json.loads(Path("package-lock.json").read_text())["packages"]
licenses = {p: d.get("license", "UNKNOWN") for p, d in packages.items() if p}
(out / "npm-licenses.json").write_text(json.dumps(licenses, indent=2))
print(len(edges), "Python files", Counter(licenses.values()))
