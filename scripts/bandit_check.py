"""Fail CI on incomplete Bandit scans, high severity, or new medium findings."""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys


def fragment_context(tree, item, path):
    # Pin direct module SQL constants and sibling-module constants imported
    # through "from . import module as alias". Never execute reviewed code.
    names = {n.id for n in ast.walk(item) if isinstance(n, ast.Name) and n.id.isupper()}
    modules = {}
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.level == 1 and not statement.module:
            for alias in statement.names:
                modules[alias.asname or alias.name] = alias.name
    sources = {path: names}
    for node in ast.walk(item):
        if (isinstance(node, ast.Attribute) and node.attr.isupper()
                and isinstance(node.value, ast.Name) and node.value.id in modules):
            sibling = path.with_name(modules[node.value.id] + ".py")
            sources.setdefault(sibling, set()).add(node.attr)
    fragments = []
    for source, selected in sources.items():
        module = tree if source == path else ast.parse(source.read_text())
        for statement in module.body:
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                if any(isinstance(t, ast.Name) and t.id in selected for t in targets):
                    fragments.append(source.name + ":" + ast.dump(statement))
    return "".join(sorted(fragments))


def sql_context(tree, line, path):
    # A reported line can be just the first literal of a multiline query.
    # Also pin the enclosing function, including its local SQL fragments and
    # parameter bindings, or the whole assignment for a module-level constant.
    for item in tree.body:
        if not item.lineno <= line <= item.end_lineno:
            continue
        if isinstance(item, ast.ClassDef):
            item = next(node for node in item.body if node.lineno <= line <= node.end_lineno)
        # Include same-module helpers directly interpolated into the
        # reported SQL, even when the helper is defined below its caller.
        helpers = {
            call.func.id
            for string in ast.walk(item)
            if isinstance(string, ast.JoinedStr) and string.lineno <= line <= string.end_lineno
            for call in ast.walk(string)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        }
        context = ast.dump(item) + fragment_context(tree, item, path)
        for helper in tree.body:
            if isinstance(helper, ast.FunctionDef) and helper.name in helpers:
                context += "\n" + ast.dump(helper) + fragment_context(tree, helper, path)
        return context
    raise ValueError("Missing SQL review context")


def findings(report):
    if report["errors"] or not report["metrics"]["_totals"]["loc"]:
        raise ValueError("Incomplete Bandit scan")
    counts = Counter()
    trees = {}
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
        if rule == "B608":
            if path not in trees:
                trees[path] = ast.parse(path.read_text())
            code += "\n" + sql_context(trees[path], issue["line_number"], path)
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
