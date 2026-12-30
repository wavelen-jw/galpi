"""A reviewed query stays approved only while its construction is unchanged."""
from copy import deepcopy

import pytest

from scripts.bandit_check import findings


@pytest.fixture
def query(tmp_path):
    path = tmp_path / "query.py"
    path.write_text(
        'def lookup(db, owner):\n'
        '    condition = "owner=?"\n'
        '    return db.execute("SELECT title FROM files WHERE " + condition, (owner,))\n'
    )
    return path, {
        "errors": [],
        "metrics": {"_totals": {"loc": 3}},
        "results": [{"issue_severity": "MEDIUM", "test_id": "B608",
                     "filename": str(path), "line_number": 3, "line_range": [3]}],
    }


def test_review_binds_local_query_construction_and_count(query):
    path, report = query
    baseline = findings(report)
    assert baseline.total() == 1
    duplicate = deepcopy(report)
    duplicate["results"] *= 2
    assert (findings(duplicate) - baseline).total() == 1
    # The flagged execute line has not moved or changed.
    path.write_text(path.read_text().replace("owner=?", "owner=? AND active"))
    assert (findings(report) - baseline).total() == 1


def test_incomplete_and_high_findings_always_fail(query):
    _, report = query
    for invalid in (dict(report, errors=["unreadable"]), dict(report, metrics={"_totals": {"loc": 0}})):
        with pytest.raises(ValueError, match="Incomplete"):
            findings(invalid)
    report["results"][0]["issue_severity"] = "HIGH"
    with pytest.raises(ValueError, match="HIGH"):
        findings(report)
