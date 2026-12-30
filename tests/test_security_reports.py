from copy import deepcopy

import pytest

from scripts.security_reports import check_images, check_locks, check_policy


def test_matching_locks():
    check_locks()


def test_incomplete_policy_fails():
    report = dict(paths=dict(scanned=["web/page.ts"]), errors=[], results=[])
    check_policy(report, ["web/page.ts"])
    with pytest.raises(ValueError):
        check_policy(report, ["web/page.ts", "tests/test_page.py"])
    for field in ("results", "errors"):
        with pytest.raises(ValueError):
            check_policy({**report, field: ["finding"]}, ["web/page.ts"])


def test_image_regressions():
    old = {"ArtifactType": "container_image", "Results": [
        {"Type": "debian", "Vulnerabilities": [
            {"PkgName": "example", "VulnerabilityID": "example-1", "Severity": "HIGH"}
        ]},
        {"Type": "python-pkg"},
    ]}
    check_images(old, old)
    for field, value in (("PkgName", "another"), ("Severity", "CRITICAL"), ("VulnerabilityID", "example-2")):
        new = deepcopy(old)
        new["Results"][0]["Vulnerabilities"][0][field] = value
        with pytest.raises(ValueError):
            check_images(old, new)
    with pytest.raises(ValueError):
        check_images(old, {**old, "Results": old["Results"][:1]})
