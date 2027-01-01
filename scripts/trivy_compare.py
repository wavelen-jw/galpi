"""Compare complete Trivy JSON snapshots locally, without building a release package."""
import argparse
import json
from pathlib import Path

ROLES = ("app", "db", "link", "proxy", "deps")
PRIORITY = ("HIGH", "CRITICAL")


def snapshot(folder):
    findings = {}
    inventory = set()
    for role in ROLES:
        report = json.loads((folder / f"{role}.json").read_bytes())
        kind = "filesystem" if role == "deps" else "container_image"
        if report["ArtifactType"] != kind or report["SchemaVersion"] != 2:
            raise ValueError(f"invalid Trivy report for {role}")
        if not isinstance(report["Results"], list):
            raise ValueError(f"invalid scan targets for {role}")
        for target in report["Results"]:
            if not isinstance(target.get("Packages"), list) or not target["Packages"]:
                raise ValueError(f"missing package inventory for {role}")
            source = target["Type"]
            # Docker tags, OS versions and embedded kit paths change between releases.
            scope = target["Target"] if role == "deps" else ""
            inventory.add((role, source, scope))
            if not isinstance(target.get("Vulnerabilities", []), list):
                raise ValueError(f"invalid findings for {role}")
            for item in target.get("Vulnerabilities", []):
                if item["Severity"] not in PRIORITY:
                    continue
                key = (role, source, scope, item["PkgName"], item["VulnerabilityID"])
                record = findings.setdefault(key, {"severity": item["Severity"], "versions": set(), "fixes": set()})
                record["versions"].add(item["InstalledVersion"])
                if item.get("FixedVersion"):
                    record["fixes"].add(item["FixedVersion"])
                if item["Severity"] == "CRITICAL":
                    record["severity"] = "CRITICAL"
        if not any(row[0] == role for row in inventory):
            raise ValueError(f"empty report for {role}")
    return inventory, findings


def compare(before, after):
    inventory, old = snapshot(before)
    current, new = snapshot(after)
    if inventory - current:
        raise ValueError(f"missing scan targets: {sorted(inventory - current)}")

    def rows(keys, data):
        return [dict(image=k[0], ecosystem=k[1], target=k[2], package=k[3], id=k[4],
                     severity=data[k]["severity"], versions=sorted(data[k]["versions"]),
                     fixes=sorted(data[k]["fixes"])) for k in sorted(keys)]

    shared = old.keys() & new.keys()
    return {
        "before": len(old), "after": len(new),
        "added": rows(new.keys() - old.keys(), new),
        "removed": rows(old.keys() - new.keys(), old),
        "escalated": rows([k for k in shared if new[k]["severity"] == "CRITICAL"
                           and old[k]["severity"] == "HIGH"], new),
        "new_fixes": rows([k for k in shared if new[k]["fixes"] - old[k]["fixes"]], new),
        "version_changes": rows([k for k in shared if new[k]["versions"] != old[k]["versions"]], new),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        result = compare(args.before, args.after)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(result[key] for key in ("added", "escalated", "new_fixes")))


if __name__ == "__main__":
    raise SystemExit(main())
